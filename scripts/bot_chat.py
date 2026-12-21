"""Chat with the Telegram bot without Telegram: the real handlers, a local DB, a fake Bot API.

Roleplay: you are Telegram id N (any number); one run = one message or tap; replies go to a log.
  .venv/Scripts/python scripts/bot_chat.py --as 1001 --name "Ann K" --username ann --cmd start
  .venv/Scripts/python scripts/bot_chat.py --as 1001 --tap-text EN  (press a button; or --tap DATA)
  .venv/Scripts/python scripts/bot_chat.py --as 1001 --say "Banner for IG"  (Cyrillic: --say-file F)
  .venv/Scripts/python scripts/bot_chat.py --as 1001 --photo shot.png --reply-to last  (TT-20c)
/commands go as --cmd new (Git Bash turns --say /new into a path); no Cyrillic on the shell line.
Read the replies in data-chat/chat-1001.log (UTF-8: the terminal garbles Cyrillic), not stdout.

What one run does
-----------------
One update goes in (`--cmd`, `--say`, `--say-file`, `--tap`, `--tap-text`, `--contact`,
`--photo`, `--document`) from the person `--as <telegram id>`. `--cmd "token my-pc"` sends
`/token my-pc`; `--say` sends text as typed (from PowerShell `--say /start` works too);
`--say-file` sends the text of a UTF-8 file (the way to write Cyrillic); `--contact +380...`
shares the person's own phone (the "Share my phone number" button). TT-20c: `--photo PATH`
sends the file as a photo (the size it declares is the file's), `--document PATH` as a
document with its name; `--caption TEXT` is their caption; `--reply-to last` (or a message
id) makes the message a reply to the bot's newest message in the chat (the way a file finds
its task: the reply to a notification, or to `/attach 12`). The recording fake serves the
given file to `getFile` and the download, in this run and in later ones (the speed bump's
button is pressed in another run); the bot's files waiting for that button are carried from
run to run in the state file, as one server process keeps them in memory.
`--name "First Last"`, `--username` and `--language-code` (the language of their Telegram
app) are remembered per id: pass them once, again only to change them (an empty
`--username` / `--language-code` clears it). The update
goes through `process_update()`, the webhook's own entry into app/bot/handlers/dispatch.py, against
DATA_DIR/tasks.db (migrated and seeded first, like the server does at startup).

`--tap DATA` presses the button with that callback data; `--tap-text LABEL` finds one by its
label: as written, then without its flag or check mark in any case, then by the last part of
its callback data (`en`, `uk`, `next`, `cancel`, `tomorrow`: ASCII for Cyrillic labels), then
by the start of a label, then by a part of one. The newest message wins; two matches are an
error, never a guess. Buttons stay pressable across runs, older messages included, until the
bot takes them off.

The Bot API is `RecordingBot`: it records every call and never touches the network. BOT_TOKEN
is ignored even when it is set: the settings get an empty token (no `BotClient` can be built
from them) and the run refuses any api that is not the recording fake.

What it prints (and appends to the transcript, `--out`, default DATA_DIR/chat-<id>.log):

    you>     your own message or tap, after a `=== <time> | tg <id> | <name> ===` line
    bot>     a message to you, then its buttons, one per line: `[label] (callback_data)`,
             `[label] (url: ...)` for a link, `[label] (shares your phone: ...)` for the phone
    edit>    the bot changed one of its earlier messages to this (the buttons go with it)
    popup>   the short notice a tapped button shows
    notify>  a message to someone else, recipient first (also appended to their own log)
    open>    you tapped a link button: the URL your browser would open
    api>     any other call: setMyCommands (the chat's "/" menu), sendDocument (name and size;
             the file is saved under DATA_DIR/downloads/<id>/), answerCallbackQuery,
             getUserProfilePhotos (the profile photo check, once a day per person;
             nobody has a photo here), getFile and downloadFile (a file you sent, TT-20c)
    log>     a warning or an error the app logged while handling the update
    error>   the run could not send what you asked (e.g. no such button)

Settings come from the process environment only: `.env` is NOT read (it holds the real bot
token and the dev DATA_DIR). DATA_DIR (`--data-dir`; default `data-chat`, relative to the repo
root like every script here), PUBLIC_URL (`--public-url` wins and is remembered for the
DATA_DIR: point it once at the dashboard stand so the login links open), ADMIN_USERNAMES plus
`--admin` (remembered; like the env list, it makes an admin on the person's first contact),
ALLOWED_USERNAMES / ALLOWED_PHONES plus `--allowed @name,+380...` (into the allowlist),
ADMIN_TELEGRAM_IDS. Teams as a local server has it (app/teams/setup.py): TEAMS_APP_ID,
TEAMS_APP_PASSWORD and TEAMS_TENANT_ID with TEAMS_TRANSPORT=log turn it on for the run, so
/notify_settings shows "Where" (`notify_out:`) to a person whose Teams chat is connected.

State between runs: the DB, plus DATA_DIR/bot_chat_state.json (the people's profiles, the
message counter, the latest messages of each chat with their buttons, the remembered flags,
the files sent and the bot's files waiting for the speed bump's button).
Runs on one DATA_DIR take turns through an OS lock on DATA_DIR/bot_chat.lock, so parallel
roleplayers are safe. A notification caused through the dashboard or the API of a server on
the same DATA_DIR goes to that server's log, not here. Refuses production (inside Railway, or
DATA_DIR=/data).
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import html
import io
import json
import logging
import mimetypes
import os
import re
import sqlite3
import sys
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import IO, Any, TextIO

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:  # `python scripts/bot_chat.py` puts scripts/ first, not the root
    sys.path.insert(0, str(ROOT))

from app.bot.client import BotApi, TelegramError, redact_bot_token  # noqa: E402
from app.bot.handlers import process_update  # noqa: E402
from app.bot.handlers.attach import (  # noqa: E402
    forget_pending,
    pending_files,
    restore_pending,
)
from app.config import Settings, normalize_username  # noqa: E402
from app.db import connect, init_db  # noqa: E402
from app.teams import current_transport, use_transport  # noqa: E402
from app.teams.setup import transport_from_settings  # noqa: E402
from app.users import get_user_by_telegram_id  # noqa: E402
from scripts.bot_poll import PROD_DATA_DIR, RAILWAY_MARKERS  # noqa: E402

DEFAULT_DATA_DIR = "data-chat"
STATE_FILE = "bot_chat_state.json"
LOCK_FILE = "bot_chat.lock"
DOWNLOADS_DIR = "downloads"
KEEP_MESSAGES = 30  # per chat: the messages whose buttons a later `--tap` can press
LOCK_TIMEOUT = 60.0
FIRST_ID = 100
# The local bot's @username (getMe's answer here; the real one is the BotFather's).
CHAT_BOT_USERNAME = "team_tasks_bot"
# The bot as the `from` of its messages (a reply's `reply_to_message`); getMe says id 1.
BOT_FROM: dict[str, Any] = {
    "id": 1,
    "is_bot": True,
    "first_name": "Team Tasks",
    "username": CHAT_BOT_USERNAME,
}
# `--say /start` from Git Bash arrives as `C:/Program Files/Git/start` (MSYS path conversion).
_MANGLED_RE = re.compile(r"[A-Za-z]:[\\/]")
INDENT = "     "  # continuation lines and buttons, under the text after "bot> "


class ChatError(Exception):
    """What the person asked for cannot be sent (exit code 2)."""


def transcript_path(data_dir: Path, telegram_id: int) -> Path:
    return data_dir / f"chat-{telegram_id}.log"


# --- the fake Bot API ------------------------------------------------------------------------


class RecordingBot:
    """`BotApi` that records every call as (method, kwargs) and answers like Telegram
    would. No network, ever: this is the only api `bot_chat` hands to the handlers."""

    def __init__(
        self, next_message_id: int = FIRST_ID, files: Mapping[str, SentFile] | None = None
    ) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.next_message_id = next_message_id
        # TT-20c: the files the person sent (`--photo`, `--document`), by Telegram file id
        self.files: dict[str, SentFile] = dict(files or {})

    def _record(self, method: str, **kwargs: Any) -> None:
        self.calls.append((method, kwargs))

    def _new_message_id(self) -> int:
        message_id = self.next_message_id
        self.next_message_id += 1
        return message_id

    async def send_message(
        self,
        chat_id: int,
        text: str,
        reply_markup: dict[str, Any] | None = None,
        disable_preview: bool = True,
        parse_mode: str | None = None,
    ) -> dict[str, Any]:
        message_id = self._new_message_id()
        self._record(
            "sendMessage",
            chat_id=chat_id,
            text=text,
            reply_markup=reply_markup,
            parse_mode=parse_mode,
            message_id=message_id,
        )
        return {"message_id": message_id, "chat": {"id": chat_id}}

    async def send_document(
        self, chat_id: int, filename: str, content: bytes, caption: str | None = None
    ) -> dict[str, Any]:
        message_id = self._new_message_id()
        self._record(
            "sendDocument", chat_id=chat_id, filename=filename, content=content, caption=caption
        )
        return {"message_id": message_id, "chat": {"id": chat_id}}

    async def edit_message_text(
        self,
        chat_id: int,
        message_id: int,
        text: str,
        reply_markup: dict[str, Any] | None = None,
    ) -> Any:
        self._record(
            "editMessageText",
            chat_id=chat_id,
            message_id=message_id,
            text=text,
            reply_markup=reply_markup,
        )
        return True

    async def answer_callback_query(self, callback_query_id: str, text: str | None = None) -> bool:
        self._record("answerCallbackQuery", callback_query_id=callback_query_id, text=text)
        return True

    async def set_webhook(self, url: str, secret: str) -> bool:
        self._record("setWebhook", url=url)
        return True

    async def delete_webhook(self) -> bool:
        self._record("deleteWebhook")
        return True

    async def get_webhook_info(self) -> dict[str, Any]:
        self._record("getWebhookInfo")
        return {"url": "", "pending_update_count": 0}

    async def get_me(self) -> dict[str, Any]:
        self._record("getMe")
        return {"id": 1, "is_bot": True, "username": CHAT_BOT_USERNAME}

    async def set_my_commands(
        self,
        commands: list[dict[str, str]],
        scope: dict[str, Any] | None = None,
        language_code: str | None = None,
    ) -> bool:
        self._record("setMyCommands", commands=commands, scope=scope, language_code=language_code)
        return True

    async def get_updates(self, offset: int | None, timeout: int) -> list[dict[str, Any]]:
        self._record("getUpdates", offset=offset, timeout=timeout)
        return []

    # TT-14's profile photo check (once a day per active person): nobody has a photo
    # here, so the dashboard shows initials; the transcript shows the check as an api line.
    async def get_user_profile_photos(self, user_id: int, limit: int = 1) -> dict[str, Any]:
        self._record("getUserProfilePhotos", user_id=user_id, limit=limit)
        return {"total_count": 0, "photos": []}

    # TT-20c: the files the person sent are served from the disk, as Telegram would
    # (a path valid for an hour, the download capped like app/bot/client.py's).
    async def get_file(self, file_id: str) -> dict[str, Any]:
        self._record("getFile", file_id=file_id)
        sent = self.files.get(file_id)
        if sent is None:
            raise TelegramError("getFile", 400, "Bad Request: invalid file_id")
        return {"file_id": file_id, "file_size": sent.size(), "file_path": sent.telegram_path}

    async def download_file(self, file_path: str, max_bytes: int) -> bytes:
        self._record("downloadFile", file_path=file_path, max_bytes=max_bytes)
        sent = next((f for f in self.files.values() if f.telegram_path == file_path), None)
        if sent is None:
            raise TelegramError("downloadFile", 404, "HTTP 404")
        try:
            content = Path(sent.path).read_bytes()
        except OSError:
            raise TelegramError("downloadFile", 404, "HTTP 404") from None
        if len(content) > max_bytes:
            raise TelegramError("downloadFile", 200, f"file larger than {max_bytes} bytes")
        return content


@dataclass(frozen=True)
class SentFile:
    """A file the person sent (`--photo`, `--document`): where it is on this disk and
    the path Telegram's `getFile` gives for it."""

    path: str
    telegram_path: str

    def size(self) -> int:
        try:
            return Path(self.path).stat().st_size
        except OSError:
            return 0


def require_fake(api: BotApi) -> RecordingBot:
    """The check before every update: only the recording fake may answer (a real check,
    not `assert`, which `python -O` drops)."""
    if not isinstance(api, RecordingBot):
        raise RuntimeError("bot_chat never talks to Telegram: the api is not RecordingBot")
    return api


# --- state between runs ----------------------------------------------------------------------


@dataclass(frozen=True)
class Profile:
    """The `from` of the person's updates, remembered per Telegram id."""

    telegram_id: int
    first_name: str
    last_name: str | None = None
    username: str | None = None
    language_code: str | None = None

    def sender(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "id": self.telegram_id,
            "is_bot": False,
            "first_name": self.first_name,
        }
        if self.last_name:
            data["last_name"] = self.last_name
        if self.username:
            data["username"] = self.username
        if self.language_code:
            data["language_code"] = self.language_code
        return data

    def title(self) -> str:
        name = " ".join(part for part in (self.first_name, self.last_name) if part)
        return f"{name} @{self.username}" if self.username else name

    def stored(self) -> dict[str, Any]:
        return {
            "first_name": self.first_name,
            "last_name": self.last_name,
            "username": self.username,
            "language_code": self.language_code,
        }


def _optional(value: object) -> str | None:
    return (value.strip() or None) if isinstance(value, str) else None


class ChatState:
    """DATA_DIR/bot_chat_state.json: profiles, the id counter, each chat's latest messages."""

    def __init__(self, path: Path, data: dict[str, Any]) -> None:
        self.path = path
        self.data = data

    @classmethod
    def load(cls, path: Path) -> ChatState:
        data: Any = {}
        if path.exists():
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                data = {}  # unreadable: start over; the next save replaces it
        return cls(path, data if isinstance(data, dict) else {})

    def save(self) -> None:
        self.data["version"] = 1
        temporary = self.path.with_name(self.path.name + ".tmp")
        text = json.dumps(self.data, ensure_ascii=False, indent=1)
        temporary.write_text(text, encoding="utf-8")
        os.replace(temporary, self.path)

    # ids: updates, messages and callback queries share one counter (unique is enough)

    @property
    def next_id(self) -> int:
        value = self.data.get("next_id")
        return value if isinstance(value, int) and value >= FIRST_ID else FIRST_ID

    @next_id.setter
    def next_id(self, value: int) -> None:
        self.data["next_id"] = value

    def take_id(self) -> int:
        value = self.next_id
        self.next_id = value + 1
        return value

    # `--admin` names, remembered for the first contacts of later runs

    def admins(self) -> list[str]:
        raw = self.data.get("admin_usernames")
        return [name for name in raw if isinstance(name, str)] if isinstance(raw, list) else []

    def add_admins(self, names: Sequence[str]) -> None:
        known = self.admins()
        known += [name for name in dict.fromkeys(names) if name not in known]
        self.data["admin_usernames"] = known

    def public_url(self, given: str | None) -> str | None:
        """`--public-url` when given (and remembered), else the one remembered, else None."""
        if given and given.strip():
            self.data["public_url"] = given.strip().rstrip("/")
        remembered = self.data.get("public_url")
        return remembered if isinstance(remembered, str) and remembered else None

    # people

    def profile(
        self,
        telegram_id: int,
        name: str | None = None,
        username: str | None = None,
        language_code: str | None = None,
    ) -> Profile:
        """The remembered profile with the given changes applied (and remembered)."""
        people = self.data.get("people")
        if not isinstance(people, dict):
            people = self.data["people"] = {}
        raw = people.get(str(telegram_id))
        stored: dict[str, Any] = raw if isinstance(raw, dict) else {}
        first = _optional(stored.get("first_name")) or f"User{telegram_id}"
        last = _optional(stored.get("last_name"))
        if name is not None and name.strip():
            first, _, rest = name.strip().partition(" ")
            last = rest.strip() or None
        handle = _optional(stored.get("username"))
        if username is not None:
            handle = _optional(username.strip().removeprefix("@"))
        code = _optional(stored.get("language_code"))
        if language_code is not None:
            code = _optional(language_code)
        profile = Profile(telegram_id, first, last, handle, code)
        people[str(telegram_id)] = profile.stored()
        return profile

    # chats

    def messages(self, chat_id: int) -> list[dict[str, Any]]:
        """The chat's latest messages, oldest first (a live list: edits stick)."""
        chats = self.data.get("chats")
        if not isinstance(chats, dict):
            chats = self.data["chats"] = {}
        raw = chats.get(str(chat_id))
        if not isinstance(raw, list) or not all(isinstance(m, dict) for m in raw):
            raw = chats[str(chat_id)] = []
        return raw

    def remember(
        self, chat_id: int, message_id: int, text: str, markup: dict[str, Any] | None
    ) -> None:
        kept = self.messages(chat_id)
        if isinstance(markup, dict) and ("keyboard" in markup or "remove_keyboard" in markup):
            for message in kept:  # one reply keyboard at a time, like Telegram
                shown = message.get("reply_markup")
                if isinstance(shown, dict) and "keyboard" in shown:
                    message["reply_markup"] = None
        kept.append({"message_id": message_id, "text": text, "reply_markup": markup})
        del kept[:-KEEP_MESSAGES]

    def edit(self, chat_id: int, message_id: int, text: str, markup: dict[str, Any] | None) -> None:
        for message in self.messages(chat_id):
            if message.get("message_id") == message_id:
                # Like Telegram: an edit without reply_markup takes the inline keyboard off.
                message.update(text=text, reply_markup=markup)

    # TT-20c: the files sent (`--photo`, `--document`), by Telegram file id

    def files(self) -> dict[str, SentFile]:
        raw = self.data.get("files")
        found: dict[str, SentFile] = {}
        for file_id, entry in (raw if isinstance(raw, dict) else {}).items():
            if not isinstance(entry, dict):
                continue
            path, telegram_path = entry.get("path"), entry.get("telegram_path")
            if (
                isinstance(file_id, str)
                and isinstance(path, str)
                and isinstance(telegram_path, str)
            ):
                found[file_id] = SentFile(path, telegram_path)
        return found

    def add_file(self, file_id: str, sent: SentFile) -> None:
        raw = self.data.get("files")
        if not isinstance(raw, dict):
            raw = self.data["files"] = {}
        raw[file_id] = {"path": sent.path, "telegram_path": sent.telegram_path}


if sys.platform == "win32":
    import msvcrt

    def _try_lock(handle: IO[bytes]) -> bool:
        handle.seek(0)
        try:
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            return False
        return True

    def _unlock(handle: IO[bytes]) -> None:
        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)

else:
    import fcntl

    def _try_lock(handle: IO[bytes]) -> bool:
        try:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return False
        return True

    def _unlock(handle: IO[bytes]) -> None:
        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


@contextlib.contextmanager
def locked(path: Path, timeout: float = LOCK_TIMEOUT) -> Iterator[None]:
    """One run at a time per DATA_DIR. An OS lock: a crashed run cannot leave it held."""
    with path.open("a+b") as handle:
        deadline = time.monotonic() + timeout
        while not _try_lock(handle):
            if time.monotonic() >= deadline:
                raise ChatError(f"another bot_chat run held {path} for {timeout:.0f} s")
            time.sleep(0.05)
        try:
            yield
        finally:
            _unlock(handle)


# --- settings ----------------------------------------------------------------------------------


def _csv(value: str | None) -> list[str]:
    return [part.strip() for part in (value or "").split(",") if part.strip()]


def data_dir_of(env: Mapping[str, str], flag: str | None) -> tuple[str, Path]:
    """(DATA_DIR as given, resolved the way Settings resolves it: relative = repo root)."""
    raw = flag or str(env.get("DATA_DIR", "")).strip() or DEFAULT_DATA_DIR
    return raw, Settings.from_env({"DATA_DIR": raw}).data_dir


def production_reason(raw_data_dir: str, data_dir: Path, env: Mapping[str, str]) -> str | None:
    marker = next((name for name in RAILWAY_MARKERS if env.get(name)), None)
    if marker is not None:
        return f"{marker} is set: this is a Railway service"
    production = PROD_DATA_DIR.as_posix()
    if raw_data_dir.rstrip("/") == production or data_dir.as_posix() == production:
        return "DATA_DIR is /data, the production volume"
    return None


def build_settings(
    env: Mapping[str, str],
    *,
    data_dir: str,
    public_url: str | None = None,
    admins: Sequence[str] = (),
    allowed: Sequence[str] = (),
) -> Settings:
    """Settings from the process environment and the flags, never with a bot token."""
    merged = {key: value for key, value in env.items() if isinstance(value, str)}
    merged["DATA_DIR"] = data_dir
    if public_url:
        merged["PUBLIC_URL"] = public_url
    merged["ADMIN_USERNAMES"] = ",".join([*_csv(merged.get("ADMIN_USERNAMES")), *admins])
    phones = [entry for entry in allowed if entry.startswith(("+", "00"))]
    names = [entry for entry in allowed if entry not in phones]
    merged["ALLOWED_PHONES"] = ",".join([*_csv(merged.get("ALLOWED_PHONES")), *phones])
    merged["ALLOWED_USERNAMES"] = ",".join([*_csv(merged.get("ALLOWED_USERNAMES")), *names])
    merged["BOT_TOKEN"] = ""  # nothing downstream can build a real client from these
    merged["BOT_WEBHOOK_SECRET"] = ""
    return Settings.from_env(merged)


# --- building the update -----------------------------------------------------------------------


@dataclass(frozen=True)
class Button:
    message: dict[str, Any]  # the message it sits on: message_id, text, reply_markup
    label: str
    data: str | None = None  # callback_data of an inline button
    url: str | None = None
    contact: bool = False  # a reply-keyboard button that shares the phone


def buttons_of(message: dict[str, Any]) -> list[Button]:
    markup = message.get("reply_markup")
    if not isinstance(markup, dict):
        return []
    found: list[Button] = []
    for key in ("inline_keyboard", "keyboard"):
        rows = markup.get(key)
        for row in rows if isinstance(rows, list) else []:
            for raw in row if isinstance(row, list) else []:
                if not isinstance(raw, dict):
                    continue
                data = raw.get("callback_data")
                url = raw.get("url")
                found.append(
                    Button(
                        message,
                        str(raw.get("text", "")),
                        data if isinstance(data, str) else None,
                        url if isinstance(url, str) else None,
                        bool(raw.get("request_contact")),
                    )
                )
    return found


def _plain_label(label: str) -> str:
    """A label without its leading flag or check mark, case-folded."""
    start = 0
    while start < len(label) and not label[start].isalnum():
        start += 1
    return label[start:].strip().casefold()


def _tail(data: str | None) -> str:
    return data.rsplit(":", 1)[-1].casefold() if data else ""


def find_button(messages: list[dict[str, Any]], *, data: str | None, text: str | None) -> Button:
    """The button to press: by exact callback data, or by label (module docstring)."""
    newest = list(reversed(messages))
    if data is not None:
        for message in newest:
            for button in buttons_of(message):
                if button.data == data:
                    return button
        raise ChatError(f"no button with callback data {data!r}{_available(newest)}")
    wanted = (text or "").strip()
    plain = _plain_label(wanted)
    rules: tuple[Callable[[Button], bool], ...] = (
        lambda b: b.label == wanted,
        lambda b: bool(plain) and _plain_label(b.label) == plain,
        lambda b: bool(plain) and _tail(b.data) == plain,
        lambda b: bool(plain) and _plain_label(b.label).startswith(plain),
        lambda b: bool(plain) and plain in _plain_label(b.label),
    )
    for rule in rules:
        for message in newest:
            matches = [button for button in buttons_of(message) if rule(button)]
            if len(matches) == 1:
                return matches[0]
            if len(matches) > 1:
                shown = "\n".join(_button_line(b, "") for b in matches)
                raise ChatError(f"{wanted!r} fits several buttons; be exact:\n{shown}")
    raise ChatError(f"no button labelled {wanted!r}{_available(newest)}")


def _available(newest: list[dict[str, Any]]) -> str:
    for message in newest:
        buttons = buttons_of(message)
        if buttons:
            return "; the latest buttons:\n" + "\n".join(_button_line(b, "") for b in buttons)
    return "; the bot has shown no buttons in this chat"


def _message_update(state: ChatState, profile: Profile, **fields: Any) -> dict[str, Any]:
    update_id = state.take_id()
    message: dict[str, Any] = {
        "message_id": state.take_id(),
        "date": int(time.time()),
        "chat": {"id": profile.telegram_id, "type": "private"},
        "from": profile.sender(),
        **fields,
    }
    return {"update_id": update_id, "message": message}


def _read_say_file(path: str) -> str:
    try:
        text = Path(path).read_text(encoding="utf-8-sig")
    except UnicodeDecodeError:
        raise ChatError(f"--say-file {path} is not UTF-8") from None
    except OSError as exc:
        raise ChatError(f"cannot read --say-file {path}: {exc.strerror or exc}") from None
    return text.replace("\r\n", "\n").rstrip("\n")


def _replied(args: argparse.Namespace, state: ChatState, profile: Profile) -> dict[str, Any] | None:
    """`--reply-to last|ID`: the bot's message the new one replies to, as Telegram puts it
    in `reply_to_message` (TT-20c: the reply is how a file finds its task)."""
    if args.reply_to is None:
        return None
    if args.tap is not None or args.tap_text is not None:
        raise ChatError("--reply-to goes with a message, not with a button press")
    wanted = args.reply_to.strip().lower()
    kept = state.messages(profile.telegram_id)
    if wanted == "last":
        message = kept[-1] if kept else None
    elif wanted.isdigit():
        message = next((m for m in kept if m.get("message_id") == int(wanted)), None)
    else:
        raise ChatError("--reply-to takes last or a message id")
    if message is None:
        raise ChatError(f"no bot message {args.reply_to!r} in this chat to reply to")
    replied: dict[str, Any] = {
        "message_id": message.get("message_id"),
        "date": int(time.time()),
        "chat": {"id": profile.telegram_id, "type": "private"},
        "from": BOT_FROM,
        "text": message.get("text") or "",
    }
    markup = message.get("reply_markup")
    if isinstance(markup, dict) and "inline_keyboard" in markup:
        replied["reply_markup"] = markup  # Telegram carries the message's inline buttons
    return replied


def _file_update(
    args: argparse.Namespace, state: ChatState, profile: Profile, **fields: Any
) -> tuple[dict[str, Any], list[str]]:
    """`--photo PATH` / `--document PATH`: the message with the file, which the fake then
    serves (TT-20c). A photo comes in two sizes, the file itself the largest (`photo[-1]`)."""
    raw = args.photo if args.photo is not None else args.document
    path = Path(raw).resolve()
    if not path.is_file():
        raise ChatError(f"no file at {raw}")
    size = path.stat().st_size
    number = state.take_id()
    file_id = f"bot-chat-file-{number}"
    kind = "photo" if args.photo is not None else "document"
    telegram_path = f"photos/file_{number}.jpg" if kind == "photo" else f"documents/file_{number}"
    state.add_file(file_id, SentFile(str(path), telegram_path))
    if kind == "photo":
        thumb = {"file_id": f"{file_id}-s", "file_unique_id": "s", "width": 90, "height": 90}
        largest = {
            "file_id": file_id,
            "file_unique_id": f"u{number}",
            "width": 1280,
            "height": 1280,
            "file_size": size,
        }
        fields["photo"] = [thumb, largest]
    else:
        fields["document"] = {
            "file_id": file_id,
            "file_unique_id": f"u{number}",
            "file_name": path.name,
            "mime_type": mimetypes.guess_type(path.name)[0] or "application/octet-stream",
            "file_size": size,
        }
    if args.caption is not None:
        fields["caption"] = args.caption
    you = [f"you> [{kind}] {path.name}, {size} bytes"]
    if args.caption is not None:
        you += block(INDENT + "caption: ", args.caption)
    return _message_update(state, profile, **fields), you


def build_update(
    args: argparse.Namespace, state: ChatState, profile: Profile
) -> tuple[dict[str, Any] | None, list[str]]:
    """(the update to send or None, the `you>` lines). None: a link button, nothing to send."""
    if args.caption is not None and args.photo is None and args.document is None:
        raise ChatError("--caption goes with --photo or --document")
    replied = _replied(args, state, profile)
    if replied is None:
        return _build_update(args, state, profile)
    update, you = _build_update(args, state, profile)
    if update is not None and isinstance(update.get("message"), dict):
        update["message"]["reply_to_message"] = replied
        first = str(replied["text"]).split("\n", 1)[0]
        you.append(f"{INDENT}(a reply to the bot's message {replied['message_id']}: {first})")
    return update, you


def _build_update(
    args: argparse.Namespace, state: ChatState, profile: Profile
) -> tuple[dict[str, Any] | None, list[str]]:
    if args.cmd is not None:
        command = args.cmd.strip().lstrip("/")
        if not command:
            raise ChatError("--cmd needs a command name, e.g. --cmd start")
        text = f"/{command}"
        return _message_update(state, profile, text=text), block("you> ", text)
    if args.say is not None or args.say_file is not None:
        text = args.say if args.say is not None else _read_say_file(args.say_file)
        if not text.strip():
            raise ChatError("Telegram does not send an empty message")
        if args.say is not None and _MANGLED_RE.match(text):
            raise ChatError(
                "this is a path, not what you typed: Git Bash rewrites an argument that starts "
                "with / (--say /start). Send commands with --cmd start (or MSYS_NO_PATHCONV=1)"
            )
        return _message_update(state, profile, text=text), block("you> ", text)
    if args.contact is not None:
        phone = args.contact.strip()
        contact: dict[str, Any] = {
            "phone_number": phone,
            "first_name": profile.first_name,
            "user_id": profile.telegram_id,
        }
        if profile.last_name:
            contact["last_name"] = profile.last_name
        return _message_update(state, profile, contact=contact), [f"you> [shares contact] {phone}"]
    if args.photo is not None or args.document is not None:
        return _file_update(args, state, profile)
    button = find_button(state.messages(profile.telegram_id), data=args.tap, text=args.tap_text)
    if button.url is not None:
        return None, [f"you> [tap] {button.label}", f"open> {button.url}"]
    if button.contact:
        raise ChatError(f"{button.label!r} shares your phone number: run --contact +380... instead")
    if button.data is None:  # a plain reply-keyboard button sends its label as a message
        return _message_update(state, profile, text=button.label), block("you> ", button.label)
    message = button.message
    update_id = state.take_id()
    callback: dict[str, Any] = {
        "id": f"bot-chat-{state.take_id()}",
        "from": profile.sender(),
        "chat_instance": f"bot-chat-{profile.telegram_id}",
        "data": button.data,
        "message": {
            "message_id": message.get("message_id"),
            "date": int(time.time()),
            "chat": {"id": profile.telegram_id, "type": "private"},
            "text": message.get("text") or "",
            "reply_markup": message.get("reply_markup"),
        },
    }
    you = f"you> [tap] {button.label} ({button.data})"
    return {"update_id": update_id, "callback_query": callback}, [you]


def asked(args: argparse.Namespace) -> str:
    """The `you>` line of a request that could not be sent."""
    if args.tap is not None:
        return f"you> [tap] ({args.tap})"
    if args.tap_text is not None:
        return f"you> [tap] {args.tap_text}"
    if args.say_file is not None:
        return f"you> [the text of {args.say_file}]"
    if args.contact is not None:
        return f"you> [shares contact] {args.contact}"
    if args.cmd is not None:
        return f"you> /{args.cmd}"
    if args.photo is not None:
        return f"you> [photo] {args.photo}"
    if args.document is not None:
        return f"you> [document] {args.document}"
    return f"you> {args.say}"


# --- the transcript ------------------------------------------------------------------------------


def block(prefix: str, text: str) -> list[str]:
    """`prefix` on the first line, INDENT on the others."""
    lines = text.split("\n")
    return [prefix + lines[0], *(INDENT + line for line in lines[1:])]


def _shown_text(text: str, parse_mode: str | None) -> str:
    """What the person reads: HTML tags rendered away."""
    if parse_mode == "HTML":
        return html.unescape(re.sub(r"<[^>]+>", "", text))
    return text


def _button_line(button: Button, indent: str = INDENT) -> str:
    if button.data is not None:
        return f"{indent}[{button.label}] ({button.data})"
    if button.url is not None:
        return f"{indent}[{button.label}] (url: {button.url})"
    if button.contact:
        return f"{indent}[{button.label}] (shares your phone: use --contact +380...)"
    return f"{indent}[{button.label}] (sends this text)"


def _markup_lines(markup: object) -> list[str]:
    if not isinstance(markup, dict):
        return []
    if markup.get("force_reply"):  # TT-20c: /attach opens the reply box
        hint = markup.get("input_field_placeholder") or ""
        return [f"{INDENT}(force_reply: the reply box opens: {hint}; answer with --reply-to last)"]
    return [_button_line(button) for button in buttons_of({"reply_markup": markup})]


def _who(conn: sqlite3.Connection, chat_id: int) -> str:
    user = get_user_by_telegram_id(conn, chat_id)
    if user is None:
        return f"tg {chat_id}"
    handle = f"@{user.username}, " if user.username else ""
    return f"{user.name} ({handle}tg {chat_id})"


def _menu_lines(kwargs: dict[str, Any]) -> list[str]:
    scope = kwargs.get("scope")
    if isinstance(scope, dict) and scope.get("type") == "chat":
        where = f'the "/" menu of chat {scope.get("chat_id")}'
    elif kwargs.get("language_code"):
        where = f'the "/" menu for language_code {kwargs["language_code"]}'
    else:
        where = 'the default "/" menu'
    lines = [f"api> setMyCommands: {where}"]
    for command in kwargs.get("commands") or []:
        lines.append(f"{INDENT}/{command.get('command')} - {command.get('description')}")
    return lines


def transcribe(
    calls: list[tuple[str, dict[str, Any]]], me: int, settings: Settings, state: ChatState
) -> tuple[list[str], dict[int, list[str]]]:
    """(my lines, {another chat: the lines for its own log}); keeps `state` in step."""
    mine: list[str] = []
    theirs: dict[int, list[str]] = {}
    conn = connect(settings.db_path)
    try:
        for method, kwargs in calls:
            chat_id = int(kwargs.get("chat_id") or 0)  # 0: a call without a chat
            if method == "sendMessage":
                raw = str(kwargs["text"])
                markup = kwargs.get("reply_markup")
                state.remember(chat_id, int(kwargs["message_id"]), raw, markup)
                text = _shown_text(raw, kwargs.get("parse_mode"))
                lines = [*block("bot> ", text), *_markup_lines(markup)]
                if chat_id == me:
                    mine += lines
                else:
                    mine += [*block(f"notify> {_who(conn, chat_id)} ", text)]
                    mine += _markup_lines(markup)
                    theirs.setdefault(chat_id, []).extend(lines)
            elif method == "editMessageText":
                raw = str(kwargs["text"])
                markup = kwargs.get("reply_markup")
                state.edit(chat_id, int(kwargs["message_id"]), raw, markup)
                lines = [*block("edit> ", raw), *_markup_lines(markup)]
                if chat_id == me:
                    mine += lines
                else:
                    theirs.setdefault(chat_id, []).extend(lines)
            elif method == "answerCallbackQuery":
                notice = kwargs.get("text")
                mine += block("popup> ", str(notice)) if notice else ["api> answerCallbackQuery"]
            elif method == "sendDocument":
                content: bytes = kwargs["content"]
                name = Path(str(kwargs["filename"])).name
                folder = settings.data_dir / DOWNLOADS_DIR / str(chat_id)
                folder.mkdir(parents=True, exist_ok=True)
                saved = folder / name
                saved.write_bytes(content)
                mine.append(f"api> sendDocument {name}, {len(content)} bytes, saved as {saved}")
                if kwargs.get("caption"):
                    mine += [INDENT + line for line in str(kwargs["caption"]).split("\n")]
            elif method == "setMyCommands":
                mine += _menu_lines(kwargs)
            else:
                mine.append(f"api> {method}")
    finally:
        conn.close()
    return mine, theirs


def append_transcript(path: Path, lines: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8", newline="\n") as handle:
        handle.write("\n".join(lines) + "\n\n")


class _Capture(logging.Handler):
    """Warnings and errors the app logs while it handles the update, as `log>` lines."""

    def __init__(self) -> None:
        super().__init__(logging.WARNING)
        self.lines: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        message = record.getMessage()
        if record.exc_info and record.exc_info[1] is not None:
            error = record.exc_info[1]
            message += f" ({type(error).__name__}: {error})"
        self.lines.append(redact_bot_token(f"log> {record.levelname} {record.name}: {message}"))


# --- one run -------------------------------------------------------------------------------------


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def converse(args: argparse.Namespace, env: Mapping[str, str], out: TextIO) -> int:
    """One update in, the replies out: stdout, the transcript, the recipients' logs."""
    telegram_id: int = args.telegram_id
    admins = [name for raw in args.admin for name in _csv(raw)]
    allowed = [entry for raw in args.allowed for entry in _csv(raw)]
    raw_data_dir, data_dir = data_dir_of(env, args.data_dir)
    reason = production_reason(raw_data_dir, data_dir, env)
    if reason is not None:
        out.write(f"error: refusing to run against the production database: {reason}\n")
        return 2
    if str(env.get("BOT_TOKEN", "")).strip():
        out.write("note: BOT_TOKEN is set and ignored: bot_chat never calls Telegram\n")
    data_dir.mkdir(parents=True, exist_ok=True)
    with locked(data_dir / LOCK_FILE):
        state = ChatState.load(data_dir / STATE_FILE)
        state.add_admins([name for name in map(normalize_username, admins) if name])
        settings = build_settings(
            env,
            data_dir=raw_data_dir,
            public_url=state.public_url(args.public_url),
            admins=state.admins(),
            allowed=allowed,
        )
        init_db(settings)
        profile = state.profile(telegram_id, args.name, args.username, args.language_code)
        path = Path(args.out) if args.out else transcript_path(data_dir, telegram_id)
        mine = [f"=== {_now()} | tg {telegram_id} | {profile.title()} ==="]
        code = 0
        theirs: dict[int, list[str]] = {}
        try:
            update, you = build_update(args, state, profile)
        except ChatError as exc:
            update, you, code = None, [asked(args), *block("error> ", str(exc))], 2
        mine += you
        if update is not None:
            api = RecordingBot(state.next_id, state.files())
            capture = _Capture()
            root = logging.getLogger()
            root.addHandler(capture)
            # TT-20c: the files waiting for the speed bump's button, as a long-lived bot
            # process keeps them (this run is one message; the press comes in another)
            forget_pending()
            restore_pending(state.data.get("pending_files"))
            # Teams on for this update as on a server with these settings, then as it was
            teams_before = current_transport()
            use_transport(transport_from_settings(settings) if settings.teams_configured else None)
            try:
                asyncio.run(process_update(update, settings, require_fake(api)))
            finally:
                use_transport(teams_before)
                root.removeHandler(capture)
                state.data["pending_files"] = pending_files()
                forget_pending()
            state.next_id = api.next_message_id
            replies, theirs = transcribe(api.calls, telegram_id, settings, state)
            mine += [*(replies or ["(no reply)"]), *capture.lines]
        state.save()
        append_transcript(path, mine)
        for chat_id, lines in theirs.items():
            head = f"=== {_now()} | tg {chat_id} | from the bot, after tg {telegram_id} acted ==="
            append_transcript(transcript_path(data_dir, chat_id), [head, *lines])
    out.write("\n".join(mine) + "\n")
    out.write(f"transcript (UTF-8, Read it): {path}\n")
    for chat_id in theirs:
        out.write(f"also appended for tg {chat_id}: {transcript_path(data_dir, chat_id)}\n")
    return code


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="scripts/bot_chat.py",
        description="Talk to the Team Tasks bot without Telegram (real handlers, local DB).",
        epilog="The docstring at the top of scripts/bot_chat.py explains the output.",
    )
    parser.add_argument(
        "--as",
        dest="telegram_id",
        type=int,
        required=True,
        metavar="TELEGRAM_ID",
        help="who is writing: any positive number stands for a Telegram account",
    )
    what = parser.add_mutually_exclusive_group(required=True)
    what.add_argument("--cmd", metavar="NAME", help='send /NAME: --cmd start, --cmd "token my-pc"')
    what.add_argument("--say", metavar="TEXT", help="send a text message")
    what.add_argument("--say-file", metavar="PATH", help="send the text of a UTF-8 file")
    what.add_argument("--tap", metavar="DATA", help="press the button with this callback data")
    what.add_argument("--tap-text", metavar="LABEL", help="press a button by its label")
    what.add_argument("--contact", metavar="PHONE", help="share your own contact (phone)")
    what.add_argument("--photo", metavar="PATH", help="send this file as a photo")
    what.add_argument("--document", metavar="PATH", help="send this file as a document")
    parser.add_argument("--caption", metavar="TEXT", help="the caption of --photo / --document")
    parser.add_argument(
        "--reply-to",
        metavar="last|MESSAGE_ID",
        help="reply to the bot's newest message (last) or to that message",
    )
    parser.add_argument("--name", help='"First Last" (remembered for this id)')
    parser.add_argument("--username", help="Telegram @username (remembered; empty clears)")
    parser.add_argument("--language-code", help="Telegram app language, e.g. uk (remembered)")
    parser.add_argument(
        "--data-dir", help=f"the DB folder (default DATA_DIR or {DEFAULT_DATA_DIR})"
    )
    parser.add_argument("--public-url", help="the links' base, the stand's URL (remembered)")
    parser.add_argument("--out", help="transcript file (default DATA_DIR/chat-<id>.log)")
    parser.add_argument(
        "--admin",
        action="append",
        default=[],
        metavar="USERNAME",
        help="add to ADMIN_USERNAMES, remembered by later runs (comma-separated too)",
    )
    parser.add_argument(
        "--allowed",
        action="append",
        default=[],
        metavar="@NAME|+PHONE",
        help="add to the allowlist (comma-separated too)",
    )
    return parser


def main(
    argv: Sequence[str] | None = None,
    env: Mapping[str, str] | None = None,
    stdout: TextIO | None = None,
) -> int:
    args = _parser().parse_args(argv)
    out = sys.stdout if stdout is None else stdout
    if args.telegram_id <= 0:
        out.write("error: --as takes a positive Telegram id\n")
        return 2
    try:
        return converse(args, os.environ if env is None else env, out)
    except ChatError as exc:  # the lock timed out
        out.write(f"error: {exc}\n")
        return 2


if __name__ == "__main__":
    if isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(errors="replace")  # flags and check marks on a cp1251 console
    sys.exit(main())
