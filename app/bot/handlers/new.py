"""/new and /cancel: the entry of the task wizard (app/bot/wizard/) and its buttons."""

from __future__ import annotations

import sqlite3
from typing import Any

from app.bot import wizard
from app.bot.access import Sender, admit
from app.bot.actions import Action, AnswerCallback, Ctx
from app.bot.handlers.common import _private_chat_id, require_active
from app.bot.i18n import t
from app.bot.language import resolve_lang
from app.config import Settings


def cmd_new(ctx: Ctx, args: str) -> list[Action]:
    """/new: the task wizard (app/bot/wizard/)."""
    user, refusal = require_active(ctx)
    if user is None:
        return refusal
    return wizard.start(ctx, user)


def cmd_cancel(ctx: Ctx, args: str) -> list[Action]:
    """/cancel: drop the open /new draft."""
    user, refusal = require_active(ctx)
    if user is None:
        return refusal
    return wizard.cancel(ctx, user)


def _wizard_callback(
    conn: sqlite3.Connection,
    settings: Settings,
    callback: dict[str, Any],
    callback_id: str,
    sender: Sender,
    data: str,
) -> list[Action]:
    user = admit(conn, settings, sender)
    lang = resolve_lang(conn, sender.telegram_id, sender.language_code, user)
    if user is None or not user.is_active:
        return [AnswerCallback(callback_id, t(lang, "access.not_active"))]
    raw_message = callback.get("message")
    message = raw_message if isinstance(raw_message, dict) else None
    chat_id = _private_chat_id(message) if message is not None else sender.telegram_id
    # A group, or not the presser's own chat: not ours.
    if chat_id is None or chat_id != sender.telegram_id:
        return [AnswerCallback(callback_id)]
    ctx = Ctx(conn, settings, chat_id, sender, user, lang)
    return wizard.on_callback(ctx, user, callback_id, data, message)
