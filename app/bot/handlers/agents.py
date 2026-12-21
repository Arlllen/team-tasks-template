"""/agents (old name /tools): the agent kit as a zip; /token: an API key for the CLI."""

from __future__ import annotations

import html
import logging

from app.auth import create_api_token
from app.bot.actions import Action, Ctx, SendDocument
from app.bot.handlers.common import require_active
from app.bot.kit import (
    KIT_FILENAME,
    KIT_TOKEN_LABEL,
    KitOwner,
    read_kit_sources,
    render_agent_kit,
)

log = logging.getLogger(__name__)


TOKEN_LABEL_MAX = 60
TOKEN_LABEL_DEFAULT = "telegram"


def cmd_token(ctx: Ctx, args: str) -> list[Action]:
    user, refusal = require_active(ctx)
    if user is None:
        return refusal
    label = " ".join(args.split())[:TOKEN_LABEL_MAX] or TOKEN_LABEL_DEFAULT
    token = create_api_token(ctx.conn, user.id, label)
    text = ctx.t(
        "token.text",
        token=html.escape(token),
        url=html.escape(ctx.settings.public_url),
        label=html.escape(label),
    )
    log.info("user #%d created an api token via the bot (label %r)", user.id, label)
    return [ctx.reply(text, parse_mode="HTML")]


def cmd_agents(ctx: Ctx, args: str) -> list[Action]:
    """/agents (old name /tools): the agent kit as a zip, with a fresh key inside (TT-41).

    The sources are read first (a kit missing on the server mints nothing); the
    key is minted like `/token`'s, label `kit`, with no hourly ceiling (the bot
    has none), and never logged.
    """
    user, refusal = require_active(ctx)
    if user is None:
        return refusal
    try:
        sources = read_kit_sources(conn=ctx.conn)
    except OSError:
        log.exception("agent kit sources are missing")
        return [ctx.reply(ctx.t("agents.missing"))]
    token = create_api_token(ctx.conn, user.id, KIT_TOKEN_LABEL)
    log.info("user #%d created an api token for an agent kit via the bot", user.id)
    content = render_agent_kit(sources, ctx.settings.public_url, KitOwner.of(user), token)
    return [SendDocument(ctx.chat_id, KIT_FILENAME, content, ctx.t("agents.caption"))]
