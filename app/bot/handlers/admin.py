"""The admin commands: /approve, /allow, /admins.

/approve and /allow write through app/admin.py (TT-68), the service the admin routes
use, so the bot's acts land in the trail (`admin_events`) with the admin as the actor;
their checks, texts and replies are the bot's own, as before. TT-102: `/approve
<email>` lets in a person who signed in with Microsoft as that email.
"""

from __future__ import annotations

from app.admin import allow, bot_approve
from app.allowlist import display, parse_entry
from app.bot.access import admins
from app.bot.actions import Action, Ctx, SendMessage
from app.bot.i18n import t
from app.bot.keyboards import get_link_keyboard
from app.bot.language import user_lang
from app.db import MAX_ROW_ID
from app.microsoft import link_by_email, link_of_user
from app.users import User, get_user_by_telegram_id

# --- admin commands -------------------------------------------------------------------


def require_admin(ctx: Ctx) -> tuple[User | None, list[Action]]:
    user = ctx.user
    if user is None or not user.is_active or not user.is_admin:
        return None, [ctx.reply(ctx.t("access.not_admin"))]
    return user, []


def cmd_approve(ctx: Ctx, args: str) -> list[Action]:
    admin, refusal = require_admin(ctx)
    if admin is None:
        return refusal
    arg = args.strip()
    entry: tuple[str, str] | None = None
    if arg.isdigit():
        if len(arg) > 19 or int(arg) > MAX_ROW_ID:
            return [ctx.reply(ctx.t("approve.usage"))]
        found = get_user_by_telegram_id(ctx.conn, int(arg))
        if found is None:
            return [ctx.reply(ctx.t("approve.no_user", id=arg))]
        act = bot_approve(ctx.conn, admin, user_id=found.id)
    elif "@" in arg[1:] and " " not in arg:
        link = link_by_email(ctx.conn, arg)
        if link is None:
            return [ctx.reply(ctx.t("approve.no_email", email=arg))]
        act = bot_approve(ctx.conn, admin, user_id=link.user_id)
    else:
        entry = parse_entry(arg) if arg else None
        if entry is None:
            return [ctx.reply(ctx.t("approve.usage"))]
        act = bot_approve(ctx.conn, admin, entry=entry, note=f"/approve by {admin.name}")
    target = act.person
    if target is None:
        if entry is not None:
            text = ctx.t("approve.added", entry=display(*entry))
        else:
            text = ctx.t("approve.no_user", id=arg)
        return [ctx.reply(text)]
    if not act.changed:
        return [ctx.reply(ctx.t("approve.already", name=target.name))]
    if target.telegram_id is None and link_of_user(ctx.conn, target.id) is not None:
        # TT-102: a Microsoft sign-up: nobody to tell in the bot
        return [ctx.reply(ctx.t("approve.done_ms", name=target.name))]
    actions: list[Action] = [ctx.reply(ctx.t("approve.done", name=target.name))]
    if target.telegram_id is not None:
        lang = user_lang(target)
        text = t(lang, "access.approved")
        actions.append(SendMessage(target.telegram_id, text, get_link_keyboard(lang)))
    return actions


def cmd_allow(ctx: Ctx, args: str) -> list[Action]:
    admin, refusal = require_admin(ctx)
    if admin is None:
        return refusal
    entry = parse_entry(args) if args.strip() else None
    if entry is None:
        return [ctx.reply(ctx.t("allow.usage"))]
    shown = display(*entry)
    # The bot's /allow lets nobody in by itself: its reply names /approve for that.
    act = allow(ctx.conn, admin, args, note=f"/allow by {admin.name}", admit_waiting=False)
    text = ctx.t("allow.added" if act.added else "allow.already", entry=shown)
    waiting = act.person
    if waiting is not None and waiting.state == "pending":
        text += ctx.t("allow.waiting", name=waiting.name, entry=shown)
    return [ctx.reply(text)]


def cmd_admins(ctx: Ctx, args: str) -> list[Action]:
    admin, refusal = require_admin(ctx)
    if admin is None:
        return refusal
    lines = [ctx.t("admins.header")]
    known_ids: set[int] = set()
    known_names: set[str] = set()
    for user in admins(ctx.conn):
        line = f"- {user.name}"
        if user.username:
            line += f" @{user.username}"
            known_names.add(user.username.lower())
        if user.telegram_id is not None:
            line += f" (tg {user.telegram_id})"
            known_ids.add(user.telegram_id)
        if not user.is_active:
            line += f" [{user.state}]"
        lines.append(line)
    for telegram_id in ctx.settings.admin_telegram_ids:
        if telegram_id not in known_ids:
            lines.append(ctx.t("admins.env_id", id=telegram_id))
    for name in ctx.settings.admin_usernames:
        if name not in known_names:
            lines.append(ctx.t("admins.env_name", name=name))
    return [ctx.reply("\n".join(lines))]
