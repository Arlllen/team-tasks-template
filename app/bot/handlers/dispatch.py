"""The update router: one update in, its actions out and performed; the inline
buttons; the command tables and the "/" menu."""

from __future__ import annotations

import asyncio
import logging
import sqlite3
from collections.abc import Callable
from typing import Any

from app.bot import wizard
from app.bot.access import Sender, admit, set_notify_mode
from app.bot.actions import (
    Action,
    AnswerCallback,
    Ctx,
    DispatchEvents,
    EditMessage,
    FetchAvatar,
    SaveTelegramFile,
    SendDocument,
    SendMessage,
    SetChatCommands,
)
from app.bot.avatars import fetch_avatar, fetch_if_due
from app.bot.client import BotApi, TelegramError
from app.bot.handlers.admin import cmd_admins, cmd_allow, cmd_approve
from app.bot.handlers.agents import cmd_agents, cmd_token
from app.bot.handlers.attach import (
    ATTACH_CALLBACK_PREFIX,
    attach_callback,
    cmd_attach,
    is_file_message,
    on_file,
    save_telegram_file,
)
from app.bot.handlers.common import _private_chat_id
from app.bot.handlers.help import cmd_whoami, text_reply
from app.bot.handlers.name import cmd_name
from app.bot.handlers.new import _wizard_callback, cmd_cancel, cmd_new
from app.bot.handlers.notify import cmd_notify_settings, notify_outlet_callback, notify_screen
from app.bot.handlers.start_login import (
    _language_callback,
    cmd_language,
    cmd_login,
    cmd_start,
    get_link_callback,
    on_contact,
)
from app.bot.handlers.tasks import cmd_tasks
from app.bot.i18n import DEFAULT_MENU_LANG, bot_commands, t
from app.bot.keyboards import (
    GET_LINK_CALLBACK,
    NOTIFY_CALLBACK_PREFIX,
    NOTIFY_OUTLET_CALLBACK_PREFIX,
    WIZARD_CALLBACK_PREFIX,
    notify_label,
)
from app.bot.language import LANG_CALLBACK_PREFIX, resolve_lang
from app.bot.notifier import TelegramNotifier
from app.config import Settings
from app.db import connect
from app.events import Notifier, dispatch_events
from app.users import NOTIFY_MODES, User

log = logging.getLogger(__name__)


# The "/" menu (setMyCommands), alphabetical (owner, 2026-09-23; `language` added
# 2026-09-24, `name` 2026-09-25, TT-52; `attach` 2026-09-26, TT-20c): agents, attach,
# language, login, name, new, notify_settings, tasks, token. Not in
# it but still answered: /start (Telegram's first-contact entry), /whoami (debug),
# /cancel (the wizard's way out), the old names /tools and /notify, and the admin
# commands. Descriptions result first (owner, 2026-09-23 late); the default menu
# is English (2026-09-24), app/bot/setup.py also sets the English, Ukrainian and
# Russian ones per Telegram app language, and each chat gets its own after a
# language choice.
BOT_COMMANDS: list[dict[str, str]] = bot_commands(DEFAULT_MENU_LANG)


# --- actions (the types live in app/bot/actions.py) ------------------------------------


async def perform(api: BotApi, action: Action) -> None:
    """Send one action. Every message goes out with the link preview disabled.

    `DispatchEvents` is not a Bot API call: `process_update()` handles it.
    """
    if isinstance(action, SendMessage):
        await api.send_message(
            action.chat_id,
            action.text,
            reply_markup=action.reply_markup,
            disable_preview=True,
            parse_mode=action.parse_mode,
        )
    elif isinstance(action, SendDocument):
        await api.send_document(action.chat_id, action.filename, action.content, action.caption)
    elif isinstance(action, AnswerCallback):
        await api.answer_callback_query(action.callback_query_id, action.text)
    elif isinstance(action, EditMessage):
        await api.edit_message_text(
            action.chat_id, action.message_id, action.text, reply_markup=action.reply_markup
        )
    elif isinstance(action, SetChatCommands):
        await api.set_my_commands(
            bot_commands(action.lang), scope={"type": "chat", "chat_id": action.chat_id}
        )


async def process_update(
    update: dict[str, Any],
    settings: Settings,
    api: BotApi,
    notifier: Notifier | None = None,
) -> None:
    """Handle one update and perform its actions; failures are logged, never raised.

    `notifier` delivers the notifications of a task created from the bot (the
    app's own notifier when called from the webhook); None means Telegram
    through `api`.
    """
    try:
        actions = await asyncio.to_thread(_handle_on_own_connection, settings, update)
    except Exception:
        log.exception("update %s: handler failed", update.get("update_id"))
        return
    queue = list(actions)
    while queue:
        action = queue.pop(0)
        if isinstance(action, SaveTelegramFile):
            # TT-20c: the download and the write; its answer and notifications go next
            queue[:0] = await save_telegram_file(api, settings, action)
            continue
        if isinstance(action, DispatchEvents):
            await _dispatch(action, settings, notifier or TelegramNotifier(api))
            continue
        if isinstance(action, FetchAvatar):
            await fetch_avatar(api, settings, action)  # logs its own failures
            continue
        try:
            await perform(api, action)
        except TelegramError as exc:
            log.warning("update %s: %s", update.get("update_id"), exc)
        except Exception as exc:
            # Never the action itself: its text or markup can hold an API token or a
            # login link. No traceback either: an exception message may quote them.
            log.error(
                "update %s: could not perform %s for chat %s: %s",
                update.get("update_id"),
                type(action).__name__,
                getattr(action, "chat_id", "-"),
                type(exc).__name__,
            )


async def _dispatch(action: DispatchEvents, settings: Settings, notifier: Notifier) -> None:
    """Notify about the events, like the API's background task does after a write."""
    try:
        await asyncio.to_thread(
            dispatch_events, settings.db_path, list(action.event_ids), notifier, settings.public_url
        )
    except Exception as exc:
        log.error("events %s: dispatch failed: %s", list(action.event_ids), type(exc).__name__)


def _handle_on_own_connection(settings: Settings, update: dict[str, Any]) -> list[Action]:
    """The update's actions, then the sender's photo when it is due (TT-14): after the
    handler, so a person it has just let in is already active. The photo check can
    never cost the answer: if it fails (e.g. "database is locked" on its timestamp
    write), the actions go out without it."""
    conn = connect(settings.db_path)
    try:
        unblock_sender(conn, update)
        actions = handle_update(conn, settings, update)
        message = update.get("message")
        try:
            photo = photo_if_due(conn, message) if isinstance(message, dict) else None
        except Exception as exc:
            # The type only: a message could quote a URL or a value.
            log.error(
                "update %s: the photo check failed: %s",
                update.get("update_id"),
                type(exc).__name__,
            )
            return actions
        return [*actions, photo] if photo is not None else actions
    finally:
        conn.close()


def unblock_sender(conn: sqlite3.Connection, update: dict[str, Any]) -> None:
    """TT-42: a person whose chat was marked blocked (a 403 on a notification) and
    who writes to the bot again gets notifications again. Never costs the answer."""
    for kind in ("message", "callback_query"):
        part = update.get(kind)
        if kind == "message" and isinstance(part, dict) and _private_chat_id(part) is None:
            return  # a group message says nothing about the person's own chat
        sender = part.get("from") if isinstance(part, dict) else None
        telegram_id = sender.get("id") if isinstance(sender, dict) else None
        if isinstance(telegram_id, int) and not isinstance(telegram_id, bool):
            try:
                with conn:
                    conn.execute(
                        "UPDATE users SET bot_blocked_at = NULL "
                        "WHERE telegram_id = ? AND bot_blocked_at IS NOT NULL",
                        (telegram_id,),
                    )
            except sqlite3.Error as exc:
                log.error("update %s: unblock: %s", update.get("update_id"), type(exc).__name__)
            return


def handle_update(
    conn: sqlite3.Connection, settings: Settings, update: dict[str, Any]
) -> list[Action]:
    message = update.get("message")
    if isinstance(message, dict):
        return handle_message(conn, settings, message)
    callback = update.get("callback_query")
    if isinstance(callback, dict):
        return handle_callback(conn, settings, callback)
    return []  # edited messages, channel posts, ...: not ours


# --- context ---------------------------------------------------------------------


def photo_if_due(conn: sqlite3.Connection, message: dict[str, Any]) -> FetchAvatar | None:
    """TT-14: after a private message (the handler has let the sender in or not by
    now), the sender's profile photo when they are active and it is due."""
    sender = Sender.from_update(message.get("from"))
    if _private_chat_id(message) is None or sender is None:
        return None
    return fetch_if_due(conn, sender.telegram_id)


def parse_command(text: str) -> tuple[str, str] | None:
    """`/Login@team_tasks_bot  now` -> ("login", "now"); None for plain text."""
    stripped = text.strip()
    if not stripped.startswith("/"):
        return None
    head, _, rest = stripped.partition(" ")
    command = head[1:].split("@", 1)[0].lower()
    return (command, rest.strip()) if command else None


def make_ctx(
    conn: sqlite3.Connection, settings: Settings, chat_id: int, sender: Sender, user: User | None
) -> Ctx:
    """The context of a reply, in the language of the person writing now."""
    lang = resolve_lang(conn, sender.telegram_id, sender.language_code, user)
    return Ctx(conn, settings, chat_id, sender, user, lang)


def handle_message(
    conn: sqlite3.Connection, settings: Settings, message: dict[str, Any]
) -> list[Action]:
    chat_id = _private_chat_id(message)
    sender = Sender.from_update(message.get("from"))
    if chat_id is None or sender is None:
        return []
    ctx = make_ctx(conn, settings, chat_id, sender, admit(conn, settings, sender))
    contact = message.get("contact")
    if isinstance(contact, dict):
        return on_contact(ctx, contact)
    if is_file_message(message):  # TT-20c: a photo or a document, before the text path
        return on_file(ctx, message)
    text = message.get("text")
    parsed = parse_command(text) if isinstance(text, str) else None
    if parsed is None:
        # Not a command: the answer to the /new wizard's question, if a draft is open.
        if ctx.user is not None and ctx.user.is_active:
            answered = wizard.on_message(ctx, ctx.user, text if isinstance(text, str) else None)
            if answered is not None:
                return answered
        return text_reply(ctx)
    command, args = parsed
    handler = COMMANDS.get(command) or ADMIN_COMMANDS.get(command)
    if handler is None:
        # Not a command we know: at the wizard's title or description step it is
        # the answer ("/r/marketing thread"), never lost for a help line.
        if ctx.user is not None and ctx.user.is_active and isinstance(text, str):
            answered = wizard.on_message(ctx, ctx.user, text, only_steps=wizard.FREE_TEXT_STEPS)
            if answered is not None:
                return answered
        return text_reply(ctx)
    return handler(ctx, args)


def handle_callback(
    conn: sqlite3.Connection, settings: Settings, callback: dict[str, Any]
) -> list[Action]:
    """Inline buttons: the language choice, the sign-in link, the /notify_settings mode
    switch and the /new wizard."""
    callback_id = callback.get("id")
    sender = Sender.from_update(callback.get("from"))
    if not isinstance(callback_id, str) or sender is None:
        return []
    data = callback.get("data")
    if isinstance(data, str) and data.startswith(LANG_CALLBACK_PREFIX):
        return _language_callback(conn, settings, callback, callback_id, sender, data)
    if data == GET_LINK_CALLBACK:  # TT-100: the button under `access.approved`
        return get_link_callback(conn, settings, callback, callback_id, sender)
    if isinstance(data, str) and data.startswith(WIZARD_CALLBACK_PREFIX):
        return _wizard_callback(conn, settings, callback, callback_id, sender, data)
    if isinstance(data, str) and data.startswith(ATTACH_CALLBACK_PREFIX):  # TT-20c
        return attach_callback(conn, settings, callback, callback_id, sender, data)
    if isinstance(data, str) and data.startswith(NOTIFY_OUTLET_CALLBACK_PREFIX):
        return notify_outlet_callback(conn, settings, callback, callback_id, sender, data)
    if not isinstance(data, str) or not data.startswith(NOTIFY_CALLBACK_PREFIX):
        return [AnswerCallback(callback_id)]
    mode = data.removeprefix(NOTIFY_CALLBACK_PREFIX)
    user = admit(conn, settings, sender)
    lang = resolve_lang(conn, sender.telegram_id, sender.language_code, user)
    if user is None or not user.is_active:
        return [AnswerCallback(callback_id, t(lang, "access.not_active"))]
    if mode not in NOTIFY_MODES:
        return [AnswerCallback(callback_id)]
    answer = t(lang, "notify.answer", label=notify_label(lang, mode))
    actions: list[Action] = [AnswerCallback(callback_id, answer)]
    if mode == user.notify_mode:
        return actions  # editing to the same text would be refused by Telegram
    set_notify_mode(conn, user.id, mode)
    message = callback.get("message")
    chat_id = _private_chat_id(message) if isinstance(message, dict) else None
    message_id = message.get("message_id") if isinstance(message, dict) else None
    if chat_id is not None and isinstance(message_id, int):
        # TT-67: the same screen as the command's, "Where" included for a connected Teams
        text, markup = notify_screen(conn, user, lang, mode)
        actions.append(EditMessage(chat_id, message_id, text, markup))
    return actions


Handler = Callable[[Ctx, str], list[Action]]

COMMANDS: dict[str, Handler] = {
    "attach": cmd_attach,  # TT-20c: a file for a task, as a reply
    "start": cmd_start,
    "language": cmd_language,
    "login": cmd_login,
    "name": cmd_name,  # TT-52: the name the team sees
    "new": cmd_new,
    "cancel": cmd_cancel,
    "token": cmd_token,
    "tasks": cmd_tasks,
    "whoami": cmd_whoami,
    "agents": cmd_agents,
    "tools": cmd_agents,  # the old name, kept as a hidden alias for a while
    "notify_settings": cmd_notify_settings,
    "notify": cmd_notify_settings,  # the old name, kept as a hidden alias
}

ADMIN_COMMANDS: dict[str, Handler] = {
    "approve": cmd_approve,
    "allow": cmd_allow,
    "admins": cmd_admins,
}
