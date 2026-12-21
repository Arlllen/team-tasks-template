"""/notify_settings (old name /notify): which notifications a person gets.

TT-67: and, for a person whose Teams chat is connected (Teams on here, linked, not
blocked), where they go: a line under the modes and a second group of buttons
(`notify_out:`); for everyone else the screen is exactly as before.
"""

from __future__ import annotations

import sqlite3
from typing import Any

from app.bot.access import Sender, admit, set_notify_mode
from app.bot.actions import Action, AnswerCallback, Ctx, EditMessage
from app.bot.handlers.common import _private_chat_id, require_active
from app.bot.i18n import t
from app.bot.keyboards import (
    NOTIFY_OUTLET_CALLBACK_PREFIX,
    notify_keyboard,
    notify_label,
    outlet_label,
)
from app.bot.language import resolve_lang
from app.config import Settings
from app.teams import teams_available
from app.teams.links import is_linked
from app.users import NOTIFY_MODES, NOTIFY_OUTLETS, User, set_notify_outlets


def notify_text(lang: str, mode: str, outlets: str | None = None) -> str:
    """What each mode means (owner, 2026-09-23 late: say it, and say how it differs
    from "My tasks", which means assigned to me everywhere). TT-67: with `outlets`,
    one more line: where they go."""
    text = t(
        lang,
        "notify.text",
        current=notify_label(lang, mode),
        mine=notify_label(lang, "mine"),
        all=notify_label(lang, "all"),
        off=notify_label(lang, "off"),
    )
    if outlets is None:
        return text
    return f"{text}\n{t(lang, 'notify.where', current=outlet_label(lang, outlets))}"


def offered_outlets(conn: sqlite3.Connection, user: User) -> str | None:
    """The person's outlets when "Where" is theirs to choose (Teams is on here and their
    Teams chat is connected, not blocked), else None: nothing about Teams is shown."""
    if teams_available() and is_linked(conn, user.id):
        return user.notify_outlets
    return None


def notify_screen(conn: sqlite3.Connection, user: User, lang: str, mode: str) -> tuple[str, Any]:
    """The /notify_settings message for `mode`: its text and its buttons."""
    outlets = offered_outlets(conn, user)
    return notify_text(lang, mode, outlets), notify_keyboard(mode, lang, outlets)


def cmd_notify_settings(ctx: Ctx, args: str) -> list[Action]:
    """/notify_settings [mine|all|off] (old name /notify)."""
    user, refusal = require_active(ctx)
    if user is None:
        return refusal
    wanted = args.strip().lower()
    if not wanted:
        mode = user.notify_mode
    elif wanted in NOTIFY_MODES:
        mode = wanted
        if mode != user.notify_mode:
            set_notify_mode(ctx.conn, user.id, mode)
    else:
        return [ctx.reply(ctx.t("notify.usage"))]
    text, markup = notify_screen(ctx.conn, user, ctx.lang, mode)
    return [ctx.reply(text, reply_markup=markup)]


def notify_outlet_callback(
    conn: sqlite3.Connection,
    settings: Settings,
    callback: dict[str, Any],
    callback_id: str,
    sender: Sender,
    data: str,
) -> list[Action]:
    """TT-67: a press in the second group (`notify_out:<outlets>`): where the notifications
    go. Only a person whose Teams chat is connected has the buttons; an old message's
    press after Teams went away is answered and changes nothing."""
    outlets = data.removeprefix(NOTIFY_OUTLET_CALLBACK_PREFIX)
    user = admit(conn, settings, sender)
    lang = resolve_lang(conn, sender.telegram_id, sender.language_code, user)
    if user is None or not user.is_active:
        return [AnswerCallback(callback_id, t(lang, "access.not_active"))]
    if outlets not in NOTIFY_OUTLETS:
        return [AnswerCallback(callback_id)]
    if offered_outlets(conn, user) is None:
        return [AnswerCallback(callback_id, t(lang, "notify.where_gone"))]
    answer = t(lang, "notify.where_answer", label=outlet_label(lang, outlets))
    actions: list[Action] = [AnswerCallback(callback_id, answer)]
    if outlets == user.notify_outlets:
        return actions  # editing to the same text would be refused by Telegram
    set_notify_outlets(conn, user.id, outlets)
    message = callback.get("message")
    chat_id = _private_chat_id(message) if isinstance(message, dict) else None
    message_id = message.get("message_id") if isinstance(message, dict) else None
    if chat_id is not None and isinstance(message_id, int):
        mode = user.notify_mode
        edit = EditMessage(
            chat_id,
            message_id,
            notify_text(lang, mode, outlets),
            notify_keyboard(mode, lang, outlets),
        )
        actions.append(edit)
    return actions
