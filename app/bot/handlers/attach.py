"""Files sent to the bot (TT-20c): `/attach`, a photo or a document, the speed bump.

Where a file goes (no stored state for it):

1. A reply to a bot message whose text ends with a task's link (`.../?task=12`):
   every notification ends so, and so do the `/attach` prompt and the answers here.
   The file becomes one comment on that task, its caption the comment's text.
2. Else an open /new draft at the description step: a photo becomes the new task's
   file at Create (its caption the description; app/bot/wizard/).
3. Else one line: reply to a task's notification, or send `/attach 12` first.

A photo is `photo[-1]`; a gallery video, a GIF (an mp4 in Telegram) and a document are
files the same way (a nameless one gets `video-` / `gif-<time>.mp4`); a voice note or a
sticker is refused with the "type not accepted" line. The replied message's task comes
from its text's last link, else from its url buttons when they open one task (the
live bot's "Created #13" carries the link only in its button).

`/attach 12` answers "send it as a reply to this message" with the task's link and
`force_reply`, so the phone opens the reply box and the file arrives through rule 1.

The numbers are the owner's (docs/DECISIONS.md, Attachments): a declared size over
15 MiB is refused before Telegram is asked for the file; over 5 MiB is the speed bump:
the bot asks first, with one button that carries a short nonce; the file waits in
this process's memory for 10 minutes (a restart loses it, and the button then says to
send it again). The handler only decides; the download and the write are the
`SaveTelegramFile` action, performed after it (`save_telegram_file`): `getFile`, the
download capped at 15 MiB, then 20a's service with the key `tg-<chat>-<message>`, so a
re-delivered update or a second press replays instead of storing twice.
"""

from __future__ import annotations

import asyncio
import io
import logging
import re
import secrets
import sqlite3
import threading
import time
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from typing import Any, BinaryIO

from app import clock
from app.attachments import FileBatch, add_comment_with_files, add_task_files
from app.boards import seen_sql, visible_board_ids
from app.bot import wizard
from app.bot.access import Sender, admit
from app.bot.actions import (
    Action,
    AnswerCallback,
    Ctx,
    DispatchEvents,
    SaveTelegramFile,
    SendMessage,
    telegram_key,
)
from app.bot.client import BotApi, TelegramError
from app.bot.handlers.common import _private_chat_id, require_active
from app.bot.i18n import t
from app.bot.keyboards import buttons_allowed, inline_keyboard, url_button
from app.bot.language import resolve_lang
from app.config import FILE_BUMP_BYTES, FILE_MAX_BYTES, MIB, Settings
from app.db import MAX_ROW_ID, connect, to_iso
from app.errors import ApiError
from app.events import task_link
from app.idempotency import KEY_TTL
from app.users import User, get_user
from app.writes import WriteResult

log = logging.getLogger(__name__)

ATTACH_CALLBACK_PREFIX = "file:"  # the speed bump's button: file:<nonce>
PENDING_TTL_SECONDS = 10 * 60  # how long a file over 5 MB waits for its button
PENDING_MAX = 200  # files waiting at once; past it the oldest goes first
FETCH_DEADLINE = 90.0  # seconds for getFile and the download (the webhook waits)
TITLE_MAX = 80  # the task's title in an answer
PHOTO = "photo"
# The other kinds taken as files (TT-20c review S1), in this order: a GIF (`animation`,
# an mp4 in Telegram) also carries a `document` for old clients, and its own fields win.
# A gallery video and a GIF are mp4 / mov, which 20a takes; the owner banned no type.
FILE_KINDS: tuple[str, ...] = ("video", "animation", "document")
# Kinds refused with the "type not accepted" line, nothing fetched: a voice note (ogg,
# not a type 20a takes) and a sticker.
REFUSED_KINDS: tuple[str, ...] = ("voice", "sticker")
# The name of a file Telegram sent without one: `<prefix>-<time>.<extension>`.
_NAMELESS_PREFIX: dict[str, str] = {"video": "video", "animation": "gif"}

# The task link that ends a bot message (app/events.py `task_link`), or a button's url.
_TASK_LINK_RE = re.compile(r"/\?task=([1-9][0-9]{0,18})\s*\Z")
_ID_RE = re.compile(r"#?([1-9][0-9]{0,18})")


# --- what a message carries --------------------------------------------------------------


@dataclass(frozen=True)
class Received:
    """The file of one message: `photo[-1]` (the largest size), a video, a GIF or a
    document."""

    kind: str  # PHOTO or one of FILE_KINDS
    file_id: str
    size: int | None  # the declared `file_size` (Telegram may leave it out)
    filename: str | None  # its own name; a photo, a nameless video or GIF: <kind>-<time>
    caption: str | None
    message_id: int


def is_file_message(message: dict[str, Any]) -> bool:
    """A photo, a file kind (a video, a GIF, a document) or a refused kind (a voice note,
    a sticker): the file path, before the text path."""
    if isinstance(message.get("photo"), list):
        return True
    return any(isinstance(message.get(kind), dict) for kind in (*FILE_KINDS, *REFUSED_KINDS))


def refused_kind(message: dict[str, Any]) -> bool:
    """A voice note or a sticker, and no file the bot takes beside it."""
    if isinstance(message.get("photo"), list):
        return False
    if any(isinstance(message.get(kind), dict) for kind in FILE_KINDS):
        return False
    return any(isinstance(message.get(kind), dict) for kind in REFUSED_KINDS)


def _whole(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def stamped_name(prefix: str, extension: str, date: int | None) -> str:
    """`<prefix>-<YYYY-MM-DD-HHMMSS>.<extension>`, the message's time in the team's day
    (Kyiv). From the message, so a re-delivered update names it the same (the
    Idempotency-Key's fingerprint)."""
    moment = datetime.fromtimestamp(date or 0, UTC).astimezone(clock.team_zone())
    return moment.strftime(f"{prefix}-%Y-%m-%d-%H%M%S.{extension}")


def photo_name(date: int | None) -> str:
    """`photo-<YYYY-MM-DD-HHMMSS>.jpg`: Telegram re-encodes every photo to JPEG and gives
    it no name."""
    return stamped_name("photo", "jpg", date)


def received_file(message: dict[str, Any]) -> Received | None:
    message_id = _whole(message.get("message_id"))
    if message_id is None:
        return None
    date = _whole(message.get("date"))
    raw_caption = message.get("caption")
    caption = raw_caption if isinstance(raw_caption, str) and raw_caption.strip() else None
    photo = message.get("photo")
    if isinstance(photo, list):
        largest = photo[-1] if photo else None
        file_id = largest.get("file_id") if isinstance(largest, dict) else None
        if not isinstance(largest, dict) or not isinstance(file_id, str) or not file_id:
            return None
        size = _whole(largest.get("file_size"))
        return Received(PHOTO, file_id, size, photo_name(date), caption, message_id)
    for kind in FILE_KINDS:
        item = message.get(kind)
        if not isinstance(item, dict):
            continue
        file_id = item.get("file_id")
        if not isinstance(file_id, str) or not file_id:
            return None
        raw_name = item.get("file_name")
        name = raw_name if isinstance(raw_name, str) and raw_name.strip() else None
        if name is None and kind in _NAMELESS_PREFIX:
            extension = "mov" if item.get("mime_type") == "video/quicktime" else "mp4"
            name = stamped_name(_NAMELESS_PREFIX[kind], extension, date)
        size = _whole(item.get("file_size"))
        return Received(kind, file_id, size, name, caption, message_id)
    return None


def _link_task(value: object) -> int | None:
    match = _TASK_LINK_RE.search(value) if isinstance(value, str) else None
    if match is None or int(match.group(1)) > MAX_ROW_ID:
        return None
    return int(match.group(1))


def _button_task(markup: object) -> int | None:
    """The task of the replied message's url buttons (`reply_markup.inline_keyboard`)
    when they open exactly one: on the live bot the "Created #13" answer carries its
    link only as the "Open task" button (TT-20c review S2). Buttons of several tasks
    (a /tasks list) name no single one."""
    rows = markup.get("inline_keyboard") if isinstance(markup, dict) else None
    found: set[int] = set()
    for row in rows if isinstance(rows, list) else []:
        for button in row if isinstance(row, list) else []:
            task_id = _link_task(button.get("url")) if isinstance(button, dict) else None
            if task_id is not None:
                found.add(task_id)
    return found.pop() if len(found) == 1 else None


def replied_task(message: dict[str, Any]) -> int | None:
    """The task whose link ends the bot message this one replies to, else the one task
    its url buttons open."""
    replied = message.get("reply_to_message")
    if not isinstance(replied, dict):
        return None
    author = replied.get("from")
    if not isinstance(author, dict) or author.get("is_bot") is not True:
        return None
    text = replied.get("text")
    if not isinstance(text, str):
        text = replied.get("caption")
    task_id = _link_task(text)
    return task_id if task_id is not None else _button_task(replied.get("reply_markup"))


# --- the task, the answers ---------------------------------------------------------------


def _task(conn: sqlite3.Connection, task_id: int, user: User) -> sqlite3.Row | None:
    """The task, or None when it is gone or (TT-93) on a board the person does not see."""
    seen = visible_board_ids(conn, user, bearer=False)
    row: sqlite3.Row | None = conn.execute(
        f"SELECT id, title FROM tasks WHERE id = ? AND {seen_sql('board_id', seen)}", (task_id,)
    ).fetchone()
    return row


def task_ref(row: sqlite3.Row) -> str:
    """`#12 Title` (the title on one line, shortened), as the notifications name it."""
    title = " ".join(str(row["title"]).split())
    if len(title) > TITLE_MAX:
        title = title[: TITLE_MAX - 3].rstrip() + "..."
    return f"#{row['id']} {title}"


def linked(
    settings: Settings, chat_id: int, lang: str, task_id: int, text: str, *, button: bool = True
) -> SendMessage:
    """`text`, then the task's link on its own line (so a reply to this message goes to
    the task), with the Open task button when the link is public."""
    url = task_link(settings.public_url, task_id)
    markup = None
    if button and buttons_allowed(url):
        markup = url_button(t(lang, "button.open_task"), url)
    return SendMessage(chat_id, f"{text}\n{url}", reply_markup=markup)


def _size(size: int, lang: str) -> str:
    """Megabytes with one decimal, a comma in Ukrainian and Russian."""
    shown = f"{size / MIB:.1f}"
    return shown if lang == "en" else shown.replace(".", ",")


def already_saved(conn: sqlite3.Connection, user_id: int, key: str) -> bool:
    """Whether this person's save under `key` is on disk (a live Idempotency-Key)."""
    cutoff = to_iso(datetime.now(UTC) - KEY_TTL)
    row = conn.execute(
        "SELECT 1 FROM idempotency_keys WHERE user_id = ? AND idem_key = ? AND created_at >= ?",
        (user_id, key, cutoff),
    ).fetchone()
    return row is not None


# --- the speed bump's files, in memory ---------------------------------------------------


@dataclass(frozen=True)
class PendingFile:
    """A file over 5 MB waiting for its button: for a task (`task_id`, a comment) or
    for the /new draft `draft_id` (the new task's photo)."""

    user_id: int
    chat_id: int
    message_id: int
    file_id: str
    size: int
    filename: str | None
    caption: str | None
    task_id: int | None
    draft_id: str | None
    created: float  # time.time()


_PENDING: dict[str, PendingFile] = {}
_PENDING_LOCK = threading.Lock()


def _clock() -> float:
    return time.time()  # the tests move it


def _drop_expired(now: float) -> None:
    for nonce in [n for n, item in _PENDING.items() if now - item.created > PENDING_TTL_SECONDS]:
        del _PENDING[nonce]


def keep_pending(item: PendingFile) -> str:
    """Keep the file for its button; returns the nonce the button carries."""
    with _PENDING_LOCK:
        _drop_expired(_clock())
        while len(_PENDING) >= PENDING_MAX:
            del _PENDING[next(iter(_PENDING))]
        nonce = secrets.token_urlsafe(6)
        _PENDING[nonce] = item
    return nonce


def find_pending(nonce: str) -> PendingFile | None:
    """The file waiting under `nonce` while its 10 minutes last. It stays after a
    press: a second press replays the first save (its key) and says so."""
    with _PENDING_LOCK:
        _drop_expired(_clock())
        return _PENDING.get(nonce)


def pending_files() -> dict[str, dict[str, Any]]:
    """The waiting files as plain data: scripts/bot_chat.py carries them from one run
    to the next (there every message is a new process; the server is one process)."""
    with _PENDING_LOCK:
        return {nonce: asdict(item) for nonce, item in _PENDING.items()}


def restore_pending(saved: object) -> None:
    """Put back what `pending_files` gave (scripts/bot_chat.py); what does not read
    is left out."""
    if not isinstance(saved, dict):
        return
    with _PENDING_LOCK:
        for nonce, fields in saved.items():
            if isinstance(nonce, str) and isinstance(fields, dict):
                try:
                    _PENDING[nonce] = PendingFile(**fields)
                except TypeError:
                    continue


def forget_pending() -> None:
    """Drop every waiting file (a restart does the same)."""
    with _PENDING_LOCK:
        _PENDING.clear()


def _bump(
    ctx: Ctx,
    user: User,
    received: Received,
    size: int,
    *,
    task_id: int | None = None,
    draft_id: str | None = None,
) -> SendMessage:
    """The question over 5 MB with its one button; the file waits for the press."""
    item = PendingFile(
        user_id=user.id,
        chat_id=ctx.chat_id,
        message_id=received.message_id,
        file_id=received.file_id,
        size=size,
        filename=received.filename,
        caption=received.caption,
        task_id=task_id,
        draft_id=draft_id,
        created=_clock(),
    )
    nonce = keep_pending(item)
    label = ctx.t("attach.bump_button", size=_size(size, ctx.lang))
    markup = inline_keyboard([[(label, f"{ATTACH_CALLBACK_PREFIX}{nonce}")]])
    text = ctx.t("attach.bump")
    if task_id is not None:
        text += f"\n{task_link(ctx.settings.public_url, task_id)}"
    return ctx.reply(text, reply_markup=markup)


# --- /attach -----------------------------------------------------------------------------


def cmd_attach(ctx: Ctx, args: str) -> list[Action]:
    """/attach 12: the reply box for the task's file."""
    user, refusal = require_active(ctx)
    if user is None:
        return refusal
    match = _ID_RE.fullmatch(args.strip())
    if match is None or int(match.group(1)) > MAX_ROW_ID:
        return [ctx.reply(ctx.t("attach.usage"))]
    task_id = int(match.group(1))
    row = _task(ctx.conn, task_id, user)
    if row is None:
        return [ctx.reply(ctx.t("attach.not_found", id=task_id))]
    text = ctx.t("attach.prompt", ref=task_ref(row))
    markup = {
        "force_reply": True,
        # Telegram takes 1-64 characters here.
        "input_field_placeholder": ctx.t("attach.placeholder", id=task_id)[:64],
    }
    link = task_link(ctx.settings.public_url, task_id)
    return [ctx.reply(f"{text}\n{link}", reply_markup=markup)]


# --- a photo or a document ---------------------------------------------------------------


def on_file(ctx: Ctx, message: dict[str, Any]) -> list[Action]:
    """A message with a photo or a document: where it goes, the cap and the bump."""
    user, refusal = require_active(ctx)
    if user is None:
        return refusal
    if refused_kind(message):  # a voice note, a sticker: not a type the tracker takes
        return [ctx.reply(ctx.t("attach.bad_type"))]
    received = received_file(message)
    if received is None:
        return [ctx.reply(ctx.t("attach.failed"))]
    task_id = replied_task(message)
    if task_id is not None:
        return _for_task(ctx, user, received, task_id)
    draft, _expired = wizard.load_draft(ctx.conn, user.id)
    if draft is not None and draft.step == "description":
        return _for_draft(ctx, user, received, draft)
    return [ctx.reply(ctx.t("attach.no_target"))]


def _for_task(ctx: Ctx, user: User, received: Received, task_id: int) -> list[Action]:
    row = _task(ctx.conn, task_id, user)
    if row is None:
        return [ctx.reply(ctx.t("attach.task_gone", id=task_id))]
    if already_saved(ctx.conn, user.id, telegram_key(ctx.chat_id, received.message_id)):
        # Telegram delivered the update again after the save: nothing twice.
        text = ctx.t("attach.already", ref=task_ref(row))
        return [linked(ctx.settings, ctx.chat_id, ctx.lang, task_id, text)]
    size = received.size or 0
    if size > FILE_MAX_BYTES:
        text = ctx.t("attach.too_large")
        return [linked(ctx.settings, ctx.chat_id, ctx.lang, task_id, text, button=False)]
    if size > FILE_BUMP_BYTES:
        return [_bump(ctx, user, received, size, task_id=task_id)]
    save = SaveTelegramFile(
        user.id,
        task_id,
        ctx.chat_id,
        received.message_id,
        received.file_id,
        received.filename,
        received.caption,
        as_comment=True,
        lang=ctx.lang,
    )
    return [save]


def _for_draft(ctx: Ctx, user: User, received: Received, draft: wizard.Draft) -> list[Action]:
    if received.kind != PHOTO:
        return [wizard.photo_only(ctx, draft)]
    size = received.size or 0
    if size > FILE_MAX_BYTES:
        return [ctx.reply(ctx.t("attach.too_large"))]
    if size > FILE_BUMP_BYTES:
        return [_bump(ctx, user, received, size, draft_id=draft.draft_id)]
    photo = wizard.DraftPhoto(
        received.file_id, received.size, received.message_id, received.filename
    )
    return wizard.take_photo(ctx, draft, photo, received.caption)


# --- the speed bump's button -------------------------------------------------------------


def attach_callback(
    conn: sqlite3.Connection,
    settings: Settings,
    callback: dict[str, Any],
    callback_id: str,
    sender: Sender,
    data: str,
) -> list[Action]:
    """`file:<nonce>`: attach the file waiting under the nonce."""
    user = admit(conn, settings, sender)
    lang = resolve_lang(conn, sender.telegram_id, sender.language_code, user)
    if user is None or not user.is_active:
        return [AnswerCallback(callback_id, t(lang, "access.not_active"))]
    raw_message = callback.get("message")
    message = raw_message if isinstance(raw_message, dict) else None
    chat_id = _private_chat_id(message) if message is not None else sender.telegram_id
    if chat_id is None or chat_id != sender.telegram_id:
        return [AnswerCallback(callback_id)]  # a group, or not the presser's own chat
    ctx = Ctx(conn, settings, chat_id, sender, user, lang)
    pending = find_pending(data.removeprefix(ATTACH_CALLBACK_PREFIX))
    if pending is None or pending.user_id != user.id:
        return [AnswerCallback(callback_id, ctx.t("attach.lost"))]
    if pending.task_id is not None:
        row = _task(conn, pending.task_id, user)
        if row is None:
            return [AnswerCallback(callback_id, ctx.t("attach.task_gone", id=pending.task_id))]
        if already_saved(conn, user.id, telegram_key(pending.chat_id, pending.message_id)):
            return [AnswerCallback(callback_id, ctx.t("attach.already", ref=task_ref(row)))]
        save = SaveTelegramFile(
            user.id,
            pending.task_id,
            pending.chat_id,
            pending.message_id,
            pending.file_id,
            pending.filename,
            pending.caption,
            as_comment=True,
            lang=lang,
        )
        return [AnswerCallback(callback_id), save]
    draft, _expired = wizard.load_draft(conn, user.id)
    if draft is None or draft.draft_id != pending.draft_id:
        return [AnswerCallback(callback_id, ctx.t("wizard.draft_over"))]
    if draft.step != "description":
        return [AnswerCallback(callback_id, ctx.t("wizard.stale"))]
    photo = wizard.DraftPhoto(pending.file_id, pending.size, pending.message_id, pending.filename)
    return [AnswerCallback(callback_id), *wizard.take_photo(ctx, draft, photo, pending.caption)]


# --- the save (performed after the handler) ----------------------------------------------


@dataclass
class _Download:
    """The downloaded bytes as a file part of 20a's `FileBatch`."""

    filename: str | None
    size: int
    file: BinaryIO


@dataclass(frozen=True)
class _Saved:
    result: WriteResult
    ref: str


def _store(settings: Settings, action: SaveTelegramFile, content: bytes) -> _Saved:
    """20a's write on a connection of its own (a worker thread): the comment with its
    file, or the created task's file, told to nobody."""
    conn = connect(settings.db_path)
    batch = FileBatch(settings)
    try:
        user = get_user(conn, action.user_id)
        if user is None or not user.is_active:
            raise ApiError(403, "forbidden", "the person is not active")
        files = batch.take([_Download(action.filename, len(content), io.BytesIO(content))])
        key = action.idempotency_key
        seen = visible_board_ids(conn, user, bearer=False)  # TT-93
        if action.as_comment:
            result = add_comment_with_files(
                conn,
                settings,
                user,
                action.task_id,
                action.caption,
                files,
                idempotency_key=key,
                seen=seen,
            )
        else:
            result = add_task_files(
                conn,
                settings,
                user,
                action.task_id,
                files,
                idempotency_key=key,
                announce=False,
                seen=seen,
            )
        row = _task(conn, action.task_id, user)
        return _Saved(result, task_ref(row) if row is not None else f"#{action.task_id}")
    finally:
        batch.cleanup()
        conn.close()


async def _fetch(api: BotApi, file_id: str) -> bytes:
    found = await api.get_file(file_id)
    path = found.get("file_path")
    if not isinstance(path, str) or not path:
        raise TelegramError("getFile", None, "no file path in the answer")
    return await api.download_file(path, FILE_MAX_BYTES)


# Why the service refused (its error code) -> the line that says it.
TOO_LARGE = "too_large"
BAD_TYPE = "bad_type"
SPACE_FULL = "space_full"
GONE = "gone"
NOT_ACTIVE = "not_active"
FAILED = "failed"
_API_REFUSALS: dict[str, str] = {
    "not_found": GONE,
    "file_too_large": TOO_LARGE,
    "bad_file_type": BAD_TYPE,
    "storage_full": SPACE_FULL,
    "forbidden": NOT_ACTIVE,
}


def _refusal(settings: Settings, action: SaveTelegramFile, why: str) -> SendMessage:
    """Why nothing was stored, in the person's language, the task's link at the end (a
    reply to this message tries again), except for a task that is gone."""
    lang, chat_id, task_id = action.lang, action.chat_id, action.task_id
    if why == GONE:
        return SendMessage(chat_id, t(lang, "attach.task_gone", id=task_id))
    if why == NOT_ACTIVE:
        return SendMessage(chat_id, t(lang, "access.not_active"))
    if not action.as_comment:
        # The /new wizard's photo: the task is there, the photo is not on it.
        text = t(lang, "wizard.photo_failed", id=task_id)
    elif why == TOO_LARGE:
        text = t(lang, "attach.too_large")
    elif why == BAD_TYPE:
        text = t(lang, "attach.bad_type")
    elif why == SPACE_FULL:
        text = t(lang, "attach.space_full")
    else:
        text = t(lang, "attach.failed")
    return linked(settings, chat_id, lang, task_id, text, button=False)


async def save_telegram_file(
    api: BotApi, settings: Settings, action: SaveTelegramFile
) -> list[Action]:
    """Perform one `SaveTelegramFile`; returns what to perform next (the answer, the
    notifications). Never raises; logs no URL, no file path and no file name."""
    who = f"user #{action.user_id}, task #{action.task_id}"
    try:
        content = await asyncio.wait_for(_fetch(api, action.file_id), FETCH_DEADLINE)
    except TelegramError as exc:
        log.warning("a file from Telegram (%s): %s", who, exc)
        return [_refusal(settings, action, TOO_LARGE if exc.too_large else FAILED)]
    except TimeoutError:
        log.warning("a file from Telegram (%s): not fetched within %d s", who, FETCH_DEADLINE)
        return [_refusal(settings, action, FAILED)]
    except Exception as exc:  # the type only: a message could quote a URL
        log.error("a file from Telegram (%s): %s", who, type(exc).__name__)
        return [_refusal(settings, action, FAILED)]
    try:
        saved = await asyncio.to_thread(_store, settings, action, content)
    except ApiError as exc:
        log.info("a file from Telegram (%s) refused: %s", who, exc.code)
        return [_refusal(settings, action, _API_REFUSALS.get(exc.code, FAILED))]
    except Exception as exc:  # e.g. "database is locked"
        log.error("a file from Telegram (%s): the save failed: %s", who, type(exc).__name__)
        return [_refusal(settings, action, FAILED)]
    result = saved.result
    state = "replayed" if result.replayed else "saved"
    log.info("a file from Telegram (%s): %s, %d bytes", who, state, len(content))
    follow: list[Action] = []
    if action.as_comment:
        lang = action.lang
        text = t(lang, "attach.already" if result.replayed else "attach.added", ref=saved.ref)
        follow.append(linked(settings, action.chat_id, action.lang, action.task_id, text))
    if result.event_ids:
        follow.append(DispatchEvents(tuple(result.event_ids)))
    return follow
