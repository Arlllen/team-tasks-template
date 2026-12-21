"""`install_bot(app, settings)`: the one call app/main.py makes to wire the bot in.

- `app.state.bot_api`: a `BotClient` when BOT_TOKEN is set, else None (bot off).
- `app.state.notifier`: the default `LogNotifier` becomes a `TelegramNotifier`
  when the bot is on (a notifier passed to `create_app` explicitly is kept).
- `POST /bot/webhook` (see app/bot/webhook.py).
- A router lifespan (merged into the app's by FastAPI) that, once the app has
  started, schedules `learn_bot_username()` (getMe -> `app.state.bot_username`,
  used by the login pages' "back to the bot" link; BOT_USERNAME is the
  fallback) and `configure_bot()`: `setWebhook` when PUBLIC_URL is https
  and BOT_WEBHOOK_SECRET is set, and `setMyCommands` for the "/" menu
  (agents, language, login, name, new, notify_settings, tasks, token): the default
  one (English, `BOT_COMMANDS`) and one per language of the person's Telegram
  app (`language_code` en / uk / ru, TT-24). A person who picks a language in
  the bot also gets a menu of their own chat (app/bot/handlers/). All of
  it is idempotent on Telegram's side and never blocks the startup.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import AsyncIterator

from fastapi import APIRouter, FastAPI

from app import instance
from app.bot.client import BotApi, BotClient, TelegramError
from app.bot.handlers import BOT_COMMANDS
from app.bot.i18n import LANGS, bot_commands
from app.bot.notifier import TelegramNotifier
from app.bot.webhook import WEBHOOK_PATH, bot_api, webhook
from app.config import Settings
from app.events import LogNotifier

log = logging.getLogger(__name__)


def command_menus() -> list[tuple[str | None, list[dict[str, str]]]]:
    """(language_code or None for the default, commands): what startup publishes."""
    return [(None, BOT_COMMANDS), *((lang, bot_commands(lang)) for lang in LANGS)]


async def configure_bot(api: BotApi, settings: Settings) -> None:
    """Point Telegram at this deployment and publish the command menu."""
    url = f"{settings.public_url}{WEBHOOK_PATH}"
    if not settings.public_url.lower().startswith("https://"):
        log.info("PUBLIC_URL is not https: webhook not set (local dev polls: scripts/bot_poll.py)")
    elif not settings.bot_webhook_secret:
        log.error("BOT_WEBHOOK_SECRET is empty: webhook not set, POST %s stays off", WEBHOOK_PATH)
    else:
        try:
            await api.set_webhook(url, settings.bot_webhook_secret)
            log.info("Telegram webhook set to %s", url)
        except TelegramError as exc:
            log.error("could not set the Telegram webhook: %s", exc)
        except Exception:
            log.exception("could not set the Telegram webhook")
    for language_code, commands in command_menus():
        which = language_code or "default"
        try:
            await api.set_my_commands(commands, language_code=language_code)
            log.info("bot command menu set: %s (%d commands)", which, len(commands))
        except TelegramError as exc:
            log.error("could not set the bot command menu (%s): %s", which, exc)
        except Exception:
            log.exception("could not set the bot command menu (%s)", which)


async def learn_bot_username(app: FastAPI, api: BotApi) -> None:
    """getMe: remember the bot's @username (without "@") in `app.state.bot_username` and
    as the instance's (app/instance.py: the kit, the dashboard's sign-in button)."""
    try:
        me = await api.get_me()
    except Exception as exc:
        log.warning("getMe failed (%s): links to the bot use BOT_USERNAME", type(exc).__name__)
        no_bot_name(app.state.settings)
        return
    username = me.get("username")
    if isinstance(username, str) and username:
        app.state.bot_username = username
        instance.learn_bot_username(username)
        log.info("the bot is @%s", username)


def no_bot_name(settings: Settings) -> None:
    """One startup line when no link to the bot can be made (BOT_USERNAME empty, getMe
    unanswered): the sign-in pages say the bot is not connected instead of a dead link."""
    if not settings.bot_username:
        log.warning(
            "no bot username (BOT_USERNAME empty, getMe unanswered): sign-in pages "
            "say the bot is not connected yet"
        )


async def _start_bot(app: FastAPI, api: BotApi, settings: Settings) -> None:
    await learn_bot_username(app, api)
    await configure_bot(api, settings)


@contextlib.asynccontextmanager
async def _bot_lifespan(app: FastAPI) -> AsyncIterator[None]:
    api = bot_api(app)
    task: asyncio.Task[None] | None = None
    if api is None:
        log.info("BOT_TOKEN is empty: the Telegram bot is off, notifications go to the log")
        no_bot_name(app.state.settings)
    else:
        settings: Settings = app.state.settings
        task = asyncio.create_task(_start_bot(app, api, settings), name="bot-setup")
        app.state.bot_setup = task
    try:
        yield
    finally:
        if task is not None and not task.done():
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task


def install_bot(app: FastAPI, settings: Settings) -> None:
    """Call before the static mount at "/" so the webhook route wins over it."""
    api: BotApi | None = BotClient(settings.bot_token) if settings.bot_token else None
    app.state.bot_api = api
    if api is not None and isinstance(getattr(app.state, "notifier", None), LogNotifier):
        app.state.notifier = TelegramNotifier(api)
    router = APIRouter(lifespan=_bot_lifespan)
    router.add_api_route(WEBHOOK_PATH, webhook, methods=["POST"], include_in_schema=False)
    app.include_router(router)
