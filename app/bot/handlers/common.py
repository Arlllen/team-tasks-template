"""What the command groups share: the private chat, the active-user gate, the login offer."""

from __future__ import annotations

from typing import Any

from app.auth import create_login_link, login_url
from app.bot.access import admin_names
from app.bot.actions import Action, Ctx, SendMessage
from app.bot.keyboards import buttons_allowed, url_button
from app.users import User


def _private_chat_id(message: dict[str, Any]) -> int | None:
    chat = message.get("chat")
    if not isinstance(chat, dict) or chat.get("type") != "private":
        return None
    chat_id = chat.get("id")
    return chat_id if isinstance(chat_id, int) and not isinstance(chat_id, bool) else None


def require_active(ctx: Ctx) -> tuple[User | None, list[Action]]:
    """(user, []) for an active user, else (None, [the explanation])."""
    user = ctx.user
    if user is None:
        return None, [ctx.reply(ctx.t("access.unknown"))]
    if user.state == "pending":
        return None, [pending_reply(ctx)]
    if not user.is_active:
        return None, [ctx.reply(ctx.t("access.disabled"))]
    return user, []


def pending_reply(ctx: Ctx) -> SendMessage:
    """`access.pending`, naming who lets the person in (TT-100)."""
    return ctx.reply(ctx.t("access.pending", admins=admin_names(ctx.conn, ctx.settings)))


def login_offer(ctx: Ctx, user: User) -> tuple[str, dict[str, Any] | None]:
    """A fresh login link for a reply: (text to append, reply markup).

    With an https PUBLIC_URL it is an "Open tasks in browser" url button and
    nothing is appended. Telegram refuses non-public URLs in buttons, so with
    an http PUBLIC_URL (local dev) the same link is appended as a text line.
    """
    url = login_url(ctx.settings, create_login_link(ctx.conn, user.id))
    if buttons_allowed(url):
        return "", url_button(ctx.t("button.open_tasks"), url)
    return "\n" + ctx.t("login.sign_in", url=url), None
