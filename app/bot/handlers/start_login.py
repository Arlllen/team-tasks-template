"""/start, /login, the allowlist gate (the shared phone) and the language question."""

from __future__ import annotations

import logging
import sqlite3
from dataclasses import replace
from typing import Any

from app.auth import create_login_link, login_url
from app.bot.access import Sender, admin_names, admins, admit, register_contact
from app.bot.actions import (
    Action,
    AnswerCallback,
    Ctx,
    EditMessage,
    SendMessage,
    SetChatCommands,
)
from app.bot.handlers.common import (
    _private_chat_id,
    login_offer,
    pending_reply,
    require_active,
)
from app.bot.handlers.tasks import open_count
from app.bot.i18n import LANGS, language_question, t
from app.bot.keyboards import (
    buttons_allowed,
    contact_keyboard,
    language_keyboard,
    remove_keyboard,
    url_button,
)
from app.bot.language import (
    LANG_CALLBACK_PREFIX,
    PURPOSES,
    mark_asked,
    resolve_lang,
    should_ask,
    store_choice,
    user_lang,
)
from app.config import LOGIN_LINK_TTL_MIN, SESSION_TTL_DAYS, Settings, normalize_phone
from app.login_intents import intent_next, parse_start_payload, start_payload
from app.users import get_user

log = logging.getLogger(__name__)


def _first_name(ctx: Ctx) -> str:
    return ctx.sender.first_name or ctx.sender.name


def _open_tasks_line(ctx: Ctx, user_id: int) -> str:
    """TT-60: the greeting of a person who is in names their open tasks, so a task
    assigned before their first /start (a pending teammate hears nothing from the bot)
    is not lost on them; nothing when there are none."""
    count = open_count(ctx.conn, user_id)
    return "\n" + ctx.t("start.open_tasks", count=count) if count else ""


# --- the language question (TT-24) -------------------------------------------------------


def ask_language(ctx: Ctx, purpose: str) -> SendMessage:
    """The three language buttons. At the gate (`start` / `login`) the question is in
    all three languages, one per line; `/language` asks in the current language."""
    text = language_question() if purpose != "set" else ctx.t("language.question")
    return ctx.reply(text, reply_markup=language_keyboard(purpose))


def cmd_language(ctx: Ctx, args: str) -> list[Action]:
    """/language: the three buttons; anyone may choose, known to the bot or not."""
    return [ask_language(ctx, "set")]


def _language_callback(
    conn: sqlite3.Connection,
    settings: Settings,
    callback: dict[str, Any],
    callback_id: str,
    sender: Sender,
    data: str,
) -> list[Action]:
    """A language button: store the choice, confirm in the new language, set the chat's
    menu, and after the question at the gate go on with /start in that language."""
    purpose, _, lang = data.removeprefix(LANG_CALLBACK_PREFIX).partition(":")
    # TT-61: the login pages' way back with a destination asks as `login_<code>`.
    wants_login, code = parse_start_payload(purpose)
    if wants_login:
        purpose = "login"
    if purpose not in PURPOSES or lang not in LANGS:
        return [AnswerCallback(callback_id)]
    raw_message = callback.get("message")
    message = raw_message if isinstance(raw_message, dict) else None
    chat_id = _private_chat_id(message) if message is not None else sender.telegram_id
    if chat_id is None or chat_id != sender.telegram_id:
        return [AnswerCallback(callback_id)]  # a group, or not the presser's own chat
    user = admit(conn, settings, sender)
    store_choice(conn, sender.telegram_id, user, lang)
    if user is not None:
        user = get_user(conn, user.id)
    ctx = Ctx(conn, settings, chat_id, sender, user, lang)
    done = ctx.t("language.done")
    message_id = message.get("message_id") if message is not None else None
    actions: list[Action] = [AnswerCallback(callback_id)]
    if isinstance(message_id, int) and not isinstance(message_id, bool):
        actions.append(EditMessage(chat_id, message_id, done))  # the buttons go
    else:
        actions.append(ctx.reply(done))
    actions.append(SetChatCommands(chat_id, lang))
    if purpose != "set":
        actions.extend(start_reply(ctx, wants_login=purpose == "login", intent=code))
    return actions


# --- member commands ----------------------------------------------------------------


def cmd_start(ctx: Ctx, args: str) -> list[Action]:
    """/start (and `/start login`, the login pages' way back): the language question
    first when it is due (app/bot/language.py `should_ask`), else the gate's answer.

    TT-61: `/start login_<code>` (the login card of a task link) is the same way
    back, and the link it mints lands on the code's destination; an unknown or
    expired code is plain `login`. The question carries the code to its answer.
    """
    wants_login, code = parse_start_payload(args)  # t.me/<bot>?start=login[_<code>]
    if should_ask(ctx.conn, ctx.sender.telegram_id, ctx.user):
        mark_asked(ctx.conn, ctx.sender.telegram_id)
        purpose = "start"
        if wants_login:
            purpose = start_payload(code) if code else "login"
        return [ask_language(ctx, purpose)]
    return start_reply(ctx, wants_login=wants_login, intent=code)


def start_reply(ctx: Ctx, *, wants_login: bool = False, intent: str | None = None) -> list[Action]:
    """What /start answers once the language is settled (`intent`: a login card's code)."""
    user = ctx.user
    if user is not None and user.is_active:
        if wants_login:
            return login_reply(ctx, next=intent_next(ctx.conn, intent) if intent else None)
        text = ctx.t(
            "start.in", name=_first_name(ctx), days=SESSION_TTL_DAYS, minutes=LOGIN_LINK_TTL_MIN
        )
        if user.is_admin:
            text += ctx.t("start.admin")
        text += _open_tasks_line(ctx, user.id)
        suffix, markup = login_offer(ctx, user)
        return [ctx.reply(text + suffix, reply_markup=markup)]
    if user is not None and user.state == "pending":
        return [pending_reply(ctx)]
    if user is not None:
        return [ctx.reply(ctx.t("access.disabled"))]
    return [ctx.reply(ctx.t("start.greeting"), reply_markup=contact_keyboard(ctx.lang))]


def on_contact(ctx: Ctx, contact: dict[str, Any]) -> list[Action]:
    if contact.get("user_id") != ctx.sender.telegram_id:
        return [ctx.reply(ctx.t("contact.not_own"), reply_markup=contact_keyboard(ctx.lang))]
    phone = normalize_phone(str(contact.get("phone_number") or ""))
    if phone is None:
        return [ctx.reply(ctx.t("contact.bad_phone"), reply_markup=remove_keyboard())]
    result = register_contact(ctx.conn, ctx.settings, ctx.sender, phone)
    if result.outcome == "conflict":
        return [ctx.reply(ctx.t("contact.conflict"), reply_markup=remove_keyboard())]
    if result.outcome == "disabled":
        return [ctx.reply(ctx.t("access.disabled"), reply_markup=remove_keyboard())]
    if result.outcome == "active":
        text = ctx.t("contact.in", name=_first_name(ctx))
        if result.user is None:
            return [ctx.reply(text, reply_markup=remove_keyboard())]
        text += _open_tasks_line(ctx, result.user.id)
        # TT-100: one message holds one markup; the link follows at once, so the person
        # just let in never has to type /login.
        let_in = replace(ctx, user=result.user)
        return [ctx.reply(text, reply_markup=remove_keyboard()), *login_reply(let_in)]
    admins_named = admin_names(ctx.conn, ctx.settings)
    text = ctx.t("contact.thanks", name=_first_name(ctx), admins=admins_named)
    actions: list[Action] = [ctx.reply(text, reply_markup=remove_keyboard())]
    if result.newly_pending:
        actions.extend(_tell_admins(ctx, phone))
    return actions


def _tell_admins(ctx: Ctx, phone: str) -> list[Action]:
    who = ctx.sender.name
    if ctx.sender.username:
        who += f" (@{ctx.sender.username}, {phone})"
    else:
        who += f" ({phone})"
    targets = [
        admin
        for admin in admins(ctx.conn)
        if admin.is_active
        and admin.telegram_id is not None
        and admin.telegram_id != ctx.sender.telegram_id
    ]
    if not targets:
        log.warning("an access request arrived but no admin can be told (none has started the bot)")
    return [
        SendMessage(admin.telegram_id, t(user_lang(admin), "admin.request", who=who, phone=phone))
        for admin in targets
        if admin.telegram_id
    ]


def cmd_login(ctx: Ctx, args: str) -> list[Action]:
    return login_reply(ctx)


def login_reply(ctx: Ctx, *, next: str | None = None) -> list[Action]:
    """A fresh login link and its hint; `next` (TT-61): where its POST lands."""
    user, refusal = require_active(ctx)
    if user is None:
        return refusal
    url = login_url(ctx.settings, create_login_link(ctx.conn, user.id, next=next))
    markup = url_button(ctx.t("button.open_tasks"), url) if buttons_allowed(url) else None
    hint = ctx.t(
        "login.hint",
        minutes=LOGIN_LINK_TTL_MIN,
        days=SESSION_TTL_DAYS,
        button=ctx.t("page.continue"),
    )
    return [ctx.reply(f"{url}\n{hint}", reply_markup=markup)]


def get_link_callback(
    conn: sqlite3.Connection,
    settings: Settings,
    callback: dict[str, Any],
    callback_id: str,
    sender: Sender,
) -> list[Action]:
    """TT-100: the button under `access.approved`: a fresh link in the presser's own
    chat, minted at the tap (the same answer as /login, refusals included)."""
    raw_message = callback.get("message")
    message = raw_message if isinstance(raw_message, dict) else None
    chat_id = _private_chat_id(message) if message is not None else sender.telegram_id
    if chat_id is None or chat_id != sender.telegram_id:
        return [AnswerCallback(callback_id)]  # a group, or not the presser's own chat
    user = admit(conn, settings, sender)
    lang = resolve_lang(conn, sender.telegram_id, sender.language_code, user)
    ctx = Ctx(conn, settings, chat_id, sender, user, lang)
    return [AnswerCallback(callback_id), *login_reply(ctx)]
