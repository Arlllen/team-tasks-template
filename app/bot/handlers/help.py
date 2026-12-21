"""The answer to any text the bot does not take (by the person's state) and /whoami."""

from __future__ import annotations

from app.bot.actions import Action, Ctx, SendMessage
from app.bot.handlers.common import login_offer, pending_reply
from app.bot.handlers.notify import offered_outlets
from app.bot.handlers.start_login import cmd_start
from app.bot.keyboards import notify_label, outlet_label


def text_reply(ctx: Ctx) -> list[Action]:
    """TT-100: a text the bot does not take, answered by who writes: a stranger gets what
    /start says, a waiting or switched-off person their state, an active one the command
    list with a fresh sign-in link."""
    user = ctx.user
    if user is None:
        return cmd_start(ctx, "")
    if user.state == "pending":
        return [pending_reply(ctx)]
    if not user.is_active:
        return [ctx.reply(ctx.t("access.disabled"))]
    line = help_line(ctx)
    suffix, markup = login_offer(ctx, user)
    return [ctx.reply(line.text + suffix, reply_markup=markup)]


def help_line(ctx: Ctx) -> SendMessage:
    """The command list; an admin's admin commands join its first line.

    `help.public` is the command line, then the "My tasks" sentence (TT-28,
    item 17); the admin suffix belongs to the commands, not after the sentence
    (review of TT-28, MF5).
    """
    admin = ctx.user is not None and ctx.user.is_active and ctx.user.is_admin
    text = ctx.t("help.public")
    if admin:
        suffix = ctx.t("help.admin")
        text = text.replace("\n", suffix + "\n", 1) if "\n" in text else text + suffix
    return ctx.reply(text)


def cmd_whoami(ctx: Ctx, args: str) -> list[Action]:
    lines = [ctx.t("whoami.id", id=ctx.sender.telegram_id)]
    user = ctx.user
    if user is None:
        lines.append(ctx.t("whoami.unknown"))
    else:
        # In words of the conversation's language, not raw codes (TT-24 review).
        lines += [
            ctx.t("whoami.name", name=user.name),
            ctx.t("whoami.state", state=ctx.t(f"state.{user.state}")),
            ctx.t("whoami.role", role=ctx.t(f"role.{user.role}")),
            ctx.t("whoami.notify", mode=notify_label(ctx.lang, user.notify_mode)),
            ctx.t("whoami.lang", lang=ctx.t(f"lang.{ctx.lang}")),
        ]
        outlets = offered_outlets(ctx.conn, user)
        if outlets is not None:  # TT-67: where they go, once Teams is connected
            lines.insert(-1, ctx.t("whoami.outlets", outlets=outlet_label(ctx.lang, outlets)))
    return [ctx.reply("\n".join(lines))]
