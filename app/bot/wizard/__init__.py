"""The `/new` wizard: create a task from the bot, one question per message.

Steps (TT-12): board -> title -> description -> assignees -> deadline ->
confirm, plus one extra stop ("past": Keep / Change) when a typed deadline
has already passed. Buttons where there is a choice, text otherwise; the
description can be skipped, every step has Cancel, and `/cancel` works
anywhere.

Every question, button, error and the summary card are in the person's
language (`ctx.lang`, TT-24): the texts are keys of app/bot/i18n/.
Statuses and board names are never typed here (boards are shown as stored).

State: one row per user in `bot_wizard` (a draft id, the step and the
answers as JSON), so a redeploy half-way loses nothing. A draft untouched
for 24 hours is dropped the next time it would be used. While a draft is
open, plain text goes to its current step; commands keep working and leave
the draft alone; `/new` asks whether to continue it or start over.

Buttons carry `new:<draft id>:<step>:<arg>`. A button acts only for the
draft it was made for (the buttons left on the messages of a cancelled or
restarted draft are dead) and only while <step> is the current one (an
older question of the same draft cannot answer out of order); the `any`
scope (Cancel, Continue, Start over) works at every step of its draft.

"Edit" on the summary card goes back to step 1 with every answer kept: each
step then shows the current value and offers to keep it.

"Create" goes through `app.tasks.create_task`, the same service
`POST /api/tasks` uses (creator = the user, status = `Not Started`, fixed: TT-38a),
and its events are dispatched the same way (`DispatchEvents`).

The description step also takes one photo (TT-20c; app/bot/handlers/attach.py
routes it here, with the 15 MB cap and the 5 MB speed bump): its caption becomes
the description, the draft keeps `photo`, the summary card says "+ 1 photo", and
Create adds a `SaveTelegramFile` that stores it as the task's file, told to nobody
(the create's own message is enough).

The package (TT-49): `draft.py` (the stored draft and reading its answers),
`dates.py` (a typed deadline read, a date shown), `screens.py` (the names,
the summary card, one screen per step, asking a step's question); this module
keeps the flow: `/new`, `/cancel`, the text answers and the buttons (tests replace
`create_task` here). The team's day is app/clock.py's.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable
from datetime import timedelta
from typing import Any

from app import clock
from app.boards import board_label
from app.bot.actions import (
    Action,
    AnswerCallback,
    Ctx,
    DispatchEvents,
    EditMessage,
    SaveTelegramFile,
    SendMessage,
)
from app.bot.keyboards import (
    WIZARD_CALLBACK_PREFIX,
    buttons_allowed,
    inline_keyboard,
    url_button,
)
from app.bot.wizard.dates import european_date as european_date
from app.bot.wizard.dates import parse_date_text as parse_date_text
from app.bot.wizard.dates import parse_day_word as parse_day_word
from app.bot.wizard.dates import show_date as show_date
from app.bot.wizard.draft import DRAFT_TTL as DRAFT_TTL
from app.bot.wizard.draft import STEPS as STEPS
from app.bot.wizard.draft import Draft as Draft
from app.bot.wizard.draft import DraftPhoto as DraftPhoto
from app.bot.wizard.draft import _selected, _text
from app.bot.wizard.draft import delete_draft as delete_draft
from app.bot.wizard.draft import draft_photo as draft_photo
from app.bot.wizard.draft import load_draft as load_draft
from app.bot.wizard.draft import new_draft as new_draft
from app.bot.wizard.draft import save_draft as save_draft
from app.bot.wizard.draft import wizard_key as wizard_key
from app.bot.wizard.screens import ANY as ANY
from app.bot.wizard.screens import CHECK as CHECK
from app.bot.wizard.screens import DEADLINE_PRESETS as DEADLINE_PRESETS
from app.bot.wizard.screens import EXCERPT_MAX as EXCERPT_MAX
from app.bot.wizard.screens import Rows as Rows
from app.bot.wizard.screens import (
    _begin,
    _button,
    _cancel,
    _excerpt,
    _go,
    _names,
    _prompt,
    _screen,
    wizard_boards,
    wizard_people,
)
from app.bot.wizard.screens import card_text as card_text
from app.errors import ApiError
from app.events import task_link
from app.tasks import TITLE_MAX, create_task, parse_title
from app.users import User, get_user, is_assignable
from app.users import display_names as display_names
from app.users import first_names as first_names

log = logging.getLogger(__name__)


TEXT_STEPS: frozenset[str] = frozenset({"title", "description", "deadline"})
# Steps whose answer is free text: there "/something" that is no known command
# is the answer, not a command (app/bot/handlers/dispatch.py routes it here).
FREE_TEXT_STEPS: frozenset[str] = frozenset({"title", "description"})


# API error codes the wizard explains in words (`wizard.reason.<code>`); any other
# code is named as it is (`wizard.reason.other`).
CREATE_FAILED_REASONS: frozenset[str] = frozenset(
    {"unknown_assignee", "bad_board", "title_required", "title_too_long"}
)


_ID_RE = re.compile(r"[0-9]{1,18}")


def _int_arg(arg: str) -> int | None:
    return int(arg) if _ID_RE.fullmatch(arg) else None


# --- commands ----------------------------------------------------------------------------


def start(ctx: Ctx, user: User) -> list[Action]:
    """`/new`: a fresh draft, or the question what to do with the open one."""
    draft, _expired = load_draft(ctx.conn, user.id)
    if draft is None:
        return _begin(ctx, user)
    title = _text(draft.data, "title")
    what = f" ({title})" if title else ""
    rows: Rows = [
        [
            _button(ctx, "button.continue", draft, ANY, "continue"),
            _button(ctx, "button.start_over", draft, ANY, "over"),
        ],
        [_cancel(ctx, draft)],
    ]
    return [ctx.reply(ctx.t("wizard.resume", what=what), reply_markup=inline_keyboard(rows))]


def cancel(ctx: Ctx, user: User) -> list[Action]:
    """`/cancel`."""
    draft, _expired = load_draft(ctx.conn, user.id)
    if draft is None:
        return [ctx.reply(ctx.t("wizard.nothing_to_cancel"))]
    delete_draft(ctx.conn, user.id, draft_id=draft.draft_id)
    return [ctx.reply(ctx.t("wizard.cancelled"))]


# --- text answers ------------------------------------------------------------------------


def on_message(
    ctx: Ctx, user: User, text: str | None, *, only_steps: frozenset[str] | None = None
) -> list[Action] | None:
    """A message that is not a command, from an active user; None when no draft is
    open (or, with `only_steps`, when the draft is at another step)."""
    draft, expired = load_draft(ctx.conn, user.id)
    if draft is None:
        return [ctx.reply(ctx.t("wizard.expired"))] if expired else None
    if only_steps is not None and draft.step not in only_steps:
        return None
    if text is None or not text.strip():
        lead = ctx.t("wizard.text_only" if draft.step in TEXT_STEPS else "wizard.use_buttons")
        return [_prompt(ctx, draft, lead)]
    if draft.step == "title":
        flat = " ".join(text.split())
        try:
            draft.data["title"] = parse_title(flat)
        except ApiError as exc:
            if exc.code == "title_too_long":
                return [ctx.reply(ctx.t("wizard.too_long", length=len(flat), limit=TITLE_MAX))]
            return [ctx.reply(ctx.t("wizard.empty_title"))]
        return _go(ctx, draft, "description")
    if draft.step == "description":
        draft.data["description"] = text.strip()
        return _go(ctx, draft, "assignees")
    if draft.step in ("deadline", "past"):
        today = clock.team_today()
        day = parse_date_text(text, today)
        if day is None:
            return [ctx.reply(ctx.t("wizard.bad_date"))]
        if day < today:
            draft.data["past"] = day.isoformat()
            return _go(ctx, draft, "past")
        draft.data.pop("past", None)
        draft.data["deadline"] = day.isoformat()
        return _go(ctx, draft, "confirm")
    # board, assignees, confirm: buttons only
    return [_prompt(ctx, draft, ctx.t("wizard.use_buttons"))]


# --- the description step's photo (TT-20c; app/bot/handlers/attach.py decides) ----------


def take_photo(ctx: Ctx, draft: Draft, photo: DraftPhoto, caption: str | None) -> list[Action]:
    """One photo at the description step: kept in the draft (a second one replaces it),
    its caption the description; Create stores it as the task's file."""
    draft.data["photo"] = photo.stored()
    if caption is not None and caption.strip():
        draft.data["description"] = caption.strip()
    return _go(ctx, draft, "assignees")


def photo_only(ctx: Ctx, draft: Draft) -> SendMessage:
    """A document at the description step: the step takes text or one photo."""
    return _prompt(ctx, draft, ctx.t("wizard.photo_only"))


# --- buttons -----------------------------------------------------------------------------

Message = dict[str, Any] | None


def _message_id(message: Message) -> int | None:
    value = message.get("message_id") if isinstance(message, dict) else None
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _close(ctx: Ctx, message: Message, text: str | None = None) -> list[Action]:
    """Take the buttons off the message a button was pressed on; `text` says what was chosen."""
    message_id = _message_id(message)
    if message_id is None or not isinstance(message, dict):
        return []
    if text is None:
        original = message.get("text")
        if not isinstance(original, str) or not original:
            return []
        text = original
    return [EditMessage(ctx.chat_id, message_id, text)]


def on_callback(
    ctx: Ctx, user: User, callback_id: str, data: str, message: Message
) -> list[Action]:
    """A `new:<draft id>:<step>:<arg>` button, pressed by an active user."""
    draft_id, _, rest = data.removeprefix(WIZARD_CALLBACK_PREFIX).partition(":")
    scope, _, arg = rest.partition(":")
    draft, expired = load_draft(ctx.conn, user.id)
    if draft is None or draft.draft_id != draft_id:
        # No draft, or a button left over from an earlier (cancelled, restarted,
        # finished) draft: it must never touch the current one.
        notice = ctx.t("wizard.expired" if expired else "wizard.draft_over")
        return [AnswerCallback(callback_id, notice), *_close(ctx, message)]
    answer = AnswerCallback(callback_id)
    if scope == ANY:
        if arg == "cancel":
            delete_draft(ctx.conn, user.id, draft_id=draft.draft_id)
            return [answer, *_close(ctx, message), ctx.reply(ctx.t("wizard.cancelled"))]
        if arg == "continue":
            return [answer, *_close(ctx, message), _prompt(ctx, draft)]
        if arg == "over":
            return [answer, *_close(ctx, message), *_begin(ctx, user)]
        return [answer]
    if scope != draft.step:
        return [AnswerCallback(callback_id, ctx.t("wizard.stale"))]
    return _BUTTONS[scope](ctx, user, draft, arg, answer, message)


def _board_button(
    ctx: Ctx, user: User, draft: Draft, arg: str, answer: AnswerCallback, message: Message
) -> list[Action]:
    board_id = _int_arg(arg)
    row = (
        ctx.conn.execute(
            "SELECT slug, name, private FROM boards WHERE id = ?", (board_id,)
        ).fetchone()
        if board_id is not None
        else None
    )
    if row is None or board_id not in wizard_boards(ctx):  # TT-93: as a board that is gone
        return [AnswerCallback(answer.callback_query_id, ctx.t("wizard.no_board"))]
    draft.data["board"] = str(row["slug"])
    shown = ctx.t("wizard.card.board", value=board_label(row["name"], row["private"]))
    return [answer, *_close(ctx, message, shown), *_go(ctx, draft, "title")]


def _title_button(
    ctx: Ctx, user: User, draft: Draft, arg: str, answer: AnswerCallback, message: Message
) -> list[Action]:
    title = _text(draft.data, "title")
    if arg != "keep" or title is None:
        return [answer]
    shown = ctx.t("wizard.card.name", value=title)
    return [answer, *_close(ctx, message, shown), *_go(ctx, draft, "description")]


def _description_button(
    ctx: Ctx, user: User, draft: Draft, arg: str, answer: AnswerCallback, message: Message
) -> list[Action]:
    if arg == "clear":
        draft.data["description"] = None
        draft.data.pop("photo", None)  # TT-20c: the step's photo goes with it
    elif arg != "keep":  # Skip and Keep: leave the field (and the photo) as it is
        return [answer]
    shown = ctx.t("wizard.card.description", value=_excerpt(_text(draft.data, "description")))
    if draft_photo(draft.data) is not None:
        shown += "\n" + ctx.t("wizard.card.photo")
    return [answer, *_close(ctx, message, shown), *_go(ctx, draft, "assignees")]


def _assignees_button(
    ctx: Ctx, user: User, draft: Draft, arg: str, answer: AnswerCallback, message: Message
) -> list[Action]:
    if arg in ("next", "nobody"):
        # TT-60: the team, pending teammates included (app/users.py)
        active = {person.id for person in wizard_people(ctx, draft)}  # TT-93: the board's
        chosen = [] if arg == "nobody" else [i for i in _selected(draft.data) if i in active]
        draft.data["assignee_ids"] = chosen
        shown = ctx.t("wizard.card.assignees", value=_names(ctx.conn, chosen, ctx.lang))
        return [answer, *_close(ctx, message, shown), *_go(ctx, draft, "deadline")]
    person_id = _int_arg(arg)
    person = get_user(ctx.conn, person_id) if person_id is not None else None
    offered = {p.id for p in wizard_people(ctx, draft)}  # TT-93: a private board's people
    if person is None or not is_assignable(ctx.conn, person.id) or person.id not in offered:
        return [AnswerCallback(answer.callback_query_id, ctx.t("wizard.not_active_person"))]
    chosen = _selected(draft.data)
    if person.id in chosen:
        chosen.remove(person.id)
    else:
        chosen.append(person.id)
    draft.data["assignee_ids"] = chosen
    save_draft(ctx.conn, draft)
    text, markup = _screen(ctx, draft)
    message_id = _message_id(message)
    if message_id is None:
        return [answer, ctx.reply(text, reply_markup=markup)]
    return [answer, EditMessage(ctx.chat_id, message_id, text, markup)]


def _deadline_button(
    ctx: Ctx, user: User, draft: Draft, arg: str, answer: AnswerCallback, message: Message
) -> list[Action]:
    value: str | None
    if arg in DEADLINE_PRESETS:
        value = (clock.team_today() + timedelta(days=DEADLINE_PRESETS[arg][1])).isoformat()
    elif arg == "none":
        value = None
    elif arg == "keep" and _text(draft.data, "deadline"):
        value = _text(draft.data, "deadline")
    else:
        return [answer]
    draft.data["deadline"] = value
    draft.data.pop("past", None)
    shown = ctx.t("wizard.card.deadline", value=show_date(value, ctx.lang))
    return [answer, *_close(ctx, message, shown), *_go(ctx, draft, "confirm")]


def _past_button(
    ctx: Ctx, user: User, draft: Draft, arg: str, answer: AnswerCallback, message: Message
) -> list[Action]:
    pending = _text(draft.data, "past")
    if arg == "keep" and pending:
        draft.data["deadline"] = pending
        draft.data.pop("past", None)
        shown = ctx.t("wizard.card.deadline", value=show_date(pending, ctx.lang))
        return [answer, *_close(ctx, message, shown), *_go(ctx, draft, "confirm")]
    if arg == "change":
        draft.data.pop("past", None)
        return [answer, *_close(ctx, message), *_go(ctx, draft, "deadline")]
    return [answer]


def _failure_reason(ctx: Ctx, exc: ApiError) -> str:
    """Why the API refused the task, in the person's words."""
    if exc.code in CREATE_FAILED_REASONS:
        return ctx.t(f"wizard.reason.{exc.code}", max=TITLE_MAX)
    return ctx.t("wizard.reason.other", code=exc.code)


def _confirm_button(
    ctx: Ctx, user: User, draft: Draft, arg: str, answer: AnswerCallback, message: Message
) -> list[Action]:
    if arg == "edit":
        return [answer, *_close(ctx, message), *_go(ctx, draft, "board")]
    if arg != "create":
        return [answer]
    data = draft.data
    body: dict[str, Any] = {
        "board": _text(data, "board"),
        "title": _text(data, "title"),
        "description": _text(data, "description"),
        "assignee_ids": _selected(data),
        "deadline": _text(data, "deadline"),
    }
    # Claim the draft first: a double tap, or Telegram delivering the same
    # update twice, must not create two tasks.
    if not delete_draft(ctx.conn, user.id, draft_id=draft.draft_id, step="confirm"):
        return [AnswerCallback(answer.callback_query_id, ctx.t("wizard.draft_over"))]
    try:
        # One Idempotency-Key per draft (TT-42): a second "Create" of the same draft,
        # e.g. after a failure that came after the commit, answers the same task.
        result = create_task(
            ctx.conn,
            user,
            body,
            idempotency_key=wizard_key(draft.draft_id),
            seen=wizard_boards(ctx),
        )
        task_id, event_ids = int(result.body["id"]), result.event_ids
    except ApiError as exc:
        save_draft(ctx.conn, draft)  # back as it was: Edit or Cancel from the card
        log.info("user #%d: the wizard's create was refused (%s)", user.id, exc.code)
        text = ctx.t(
            "wizard.create_failed",
            why=_failure_reason(ctx, exc),
            edit=ctx.t("button.edit"),
            cancel=ctx.t("button.cancel"),
        )
        return [answer, ctx.reply(text)]
    except Exception as exc:  # e.g. "database is locked": keep the draft, say so
        try:
            save_draft(ctx.conn, draft)
        except Exception as again:
            log.error(
                "user #%d: the draft could not be put back: %s", user.id, type(again).__name__
            )
        log.error("user #%d: the wizard's create failed: %s", user.id, type(exc).__name__)
        text = ctx.t("wizard.create_error", create=ctx.t("button.create"))
        return [AnswerCallback(answer.callback_query_id, text)]
    log.info("user #%d created task #%d from the bot", user.id, task_id)
    text = ctx.t("wizard.created", id=task_id, title=body["title"])
    url = task_link(ctx.settings.public_url, task_id)
    markup = url_button(ctx.t("button.open_task"), url) if buttons_allowed(url) else None
    if markup is None:
        text += f"\n{url}"
    actions: list[Action] = [
        answer,
        *_close(ctx, message),
        ctx.reply(text, reply_markup=markup),
        DispatchEvents(tuple(event_ids)),
    ]
    photo = draft_photo(data)
    if photo is not None:
        # TT-20c: the description step's photo, the task's file; told to nobody (the
        # create's own message is enough). A failed save says so after this answer.
        save = SaveTelegramFile(
            user.id,
            task_id,
            ctx.chat_id,
            photo.message_id,
            photo.file_id,
            photo.name,
            None,
            as_comment=False,
            lang=ctx.lang,
        )
        actions.append(save)
    return actions


ButtonHandler = Callable[[Ctx, User, Draft, str, AnswerCallback, Message], list[Action]]

_BUTTONS: dict[str, ButtonHandler] = {
    "board": _board_button,
    "title": _title_button,
    "description": _description_button,
    "assignees": _assignees_button,
    "deadline": _deadline_button,
    "past": _past_button,
    "confirm": _confirm_button,
}
