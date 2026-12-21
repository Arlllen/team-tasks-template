"""`POST /bot/webhook`: Telegram delivers updates here (production, https only).

Telegram sends the secret chosen at `setWebhook` in the header
`X-Telegram-Bot-Api-Secret-Token`; anything without it is refused before the
body is read. With the bot off (no BOT_TOKEN) or no BOT_WEBHOOK_SECRET the
route answers 404: it does not exist. An accepted update always gets 200,
even when handling it failed (logged): a non-200 makes Telegram re-deliver
the same update again and again.
"""

from __future__ import annotations

import hmac
import logging
from typing import Any

from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse

from app.bot.client import BotApi
from app.bot.handlers import process_update
from app.deps import get_notifier, get_settings
from app.errors import error_response

log = logging.getLogger(__name__)

WEBHOOK_PATH = "/bot/webhook"
SECRET_HEADER = "X-Telegram-Bot-Api-Secret-Token"


def bot_api(app: FastAPI) -> BotApi | None:
    api: BotApi | None = getattr(app.state, "bot_api", None)
    return api


async def webhook(request: Request) -> Response:
    settings = get_settings(request)
    api = bot_api(request.app)
    if api is None or not settings.bot_webhook_secret:
        return error_response(404, "not_found", "the Telegram webhook is not enabled here")
    presented = request.headers.get(SECRET_HEADER)
    if presented is None:
        return error_response(401, "unauthorized", "webhook secret header missing")
    if not hmac.compare_digest(presented.encode(), settings.bot_webhook_secret.encode()):
        return error_response(403, "forbidden", "wrong webhook secret")
    ok = JSONResponse({"ok": True})
    try:
        update: Any = await request.json()
    except ValueError:
        log.warning("webhook: the body is not JSON; ignored")
        return ok
    if not isinstance(update, dict):
        log.warning("webhook: the body is not a Telegram Update object; ignored")
        return ok
    try:
        # The app's notifier: a task created with /new notifies like one made via the API.
        await process_update(update, settings, api, get_notifier(request))
    except Exception:
        log.exception("webhook: update %s failed", update.get("update_id"))
    return ok
