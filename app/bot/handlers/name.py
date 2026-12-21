"""/name: the name the team sees (TT-52), set with the website's rule (`PATCH /api/me`,
app/users.py `clean_name`): trimmed, 2 to 40 characters, one line, at least one letter.

`/name New Name` stores it and repeats it; a name that breaks the rule gets the rule in one
sentence; `/name` alone shows the current name and how to change it. The bot itself never
writes over a stored name (app/bot/access.py), so the chosen one stays.
"""

from __future__ import annotations

import logging

from app.bot.actions import Action, Ctx
from app.bot.handlers.common import require_active
from app.users import clean_name, set_name

log = logging.getLogger(__name__)


def cmd_name(ctx: Ctx, args: str) -> list[Action]:
    """/name [New Name]."""
    user, refusal = require_active(ctx)
    if user is None:
        return refusal
    if not args.strip():
        return [ctx.reply(ctx.t("name.current", name=user.name))]
    name = clean_name(args)
    if name is None:
        return [ctx.reply(ctx.t("name.bad"))]
    if name != user.name:
        set_name(ctx.conn, user.id, name)
        log.info("user #%d changed their name in the bot", user.id)
    return [ctx.reply(ctx.t("name.done", name=name))]
