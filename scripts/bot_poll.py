"""Local dev runner for the Telegram bot: long polling instead of the webhook.

    python scripts/bot_poll.py --check        # token, webhook and DB checks, then exit
    python scripts/bot_poll.py                # poll until Ctrl+C
    python scripts/bot_poll.py --take-over    # delete a set webhook first, then poll
    python scripts/bot_poll.py --once         # one getUpdates round, then exit

It reads the same settings as the server (`.env` in the repo root, then the
environment), migrates the local DB and feeds every update to the same
handlers the webhook uses. Run `python -m app` next to it so the login links
it hands out open.

Guards:
- It refuses to run while a webhook is set (production is using the bot),
  unless `--take-over` deletes that webhook. The production app sets the
  webhook again at its next start (redeploy or restart it after testing).
- It refuses to run against the production database: inside Railway (any
  RAILWAY_* service variable), with DATA_DIR=/data, or with an https PUBLIC_URL.

It never calls setMyCommands; the deployed app does that at startup.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
import sys
from collections.abc import Mapping
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:  # `python scripts/bot_poll.py` puts scripts/ first, not the root
    sys.path.insert(0, str(ROOT))

from app.bot.client import BotApi, BotClient, TelegramError  # noqa: E402
from app.bot.handlers import process_update  # noqa: E402
from app.config import Settings, load_settings  # noqa: E402
from app.db import init_db  # noqa: E402

log = logging.getLogger("bot_poll")

PROD_DATA_DIR = Path("/data")
RAILWAY_MARKERS = ("RAILWAY_ENVIRONMENT", "RAILWAY_PROJECT_ID", "RAILWAY_SERVICE_ID")


class PollRefused(Exception):
    """A guard stopped the runner (exit code 2)."""


def production_reason(settings: Settings, env: Mapping[str, str]) -> str | None:
    """Why this looks like the production database, or None."""
    marker = next((name for name in RAILWAY_MARKERS if env.get(name)), None)
    if marker is not None:
        return f"{marker} is set: this is a Railway service"
    if settings.data_dir.as_posix() == PROD_DATA_DIR.as_posix():
        return "DATA_DIR is /data, the production volume"
    if settings.public_url.lower().startswith("https://"):
        return f"PUBLIC_URL is https ({settings.public_url}): production uses the webhook"
    return None


async def preflight(api: BotApi, settings: Settings, *, take_over: bool) -> str:
    """Check the token and the webhook; returns the bot's @username."""
    me = await api.get_me()
    username = str(me.get("username") or "?")
    info = await api.get_webhook_info()
    url = str(info.get("url") or "")
    pending = info.get("pending_update_count", 0)
    if url:
        if not take_over:
            raise PollRefused(
                f"a webhook is set ({url}): production is using @{username}. Rerun with "
                "--take-over to delete it (the deployed app sets it again at its next start)."
            )
        await api.delete_webhook()
        log.warning("webhook %s deleted; restart or redeploy production afterwards", url)
    log.info("bot @%s, pending updates: %s, database %s", username, pending, settings.db_path)
    return username


async def poll(api: BotApi, settings: Settings, *, once: bool = False, timeout: int = 25) -> int:
    """Feed updates to the handlers until cancelled; returns how many were handled."""
    offset: int | None = None
    handled = 0
    while True:
        try:
            updates = await api.get_updates(offset, timeout)
        except TelegramError as exc:
            if once:
                raise
            log.warning("getUpdates failed (%s); retrying in 5 s", exc)
            await asyncio.sleep(5)
            continue
        for update in updates:
            update_id = update.get("update_id")
            if isinstance(update_id, int):
                offset = update_id + 1
            await process_update(update, settings, api)
            handled += 1
        if once:
            if offset is not None:  # confirm what was handled, like the next poll would
                await api.get_updates(offset, 0)
            return handled


async def run(args: argparse.Namespace, settings: Settings, api: BotApi) -> int:
    await preflight(api, settings, take_over=args.take_over)
    if args.check:
        log.info("checks passed; not polling (--check)")
        return 0
    log.info("polling; stop with Ctrl+C")
    handled = await poll(api, settings, once=args.once, timeout=args.poll_timeout)
    log.info("handled %d update(s)", handled)
    return 0


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="scripts/bot_poll.py", description="Team Tasks bot, local long polling (dev only)"
    )
    parser.add_argument("--take-over", action="store_true", help="delete a set webhook first")
    parser.add_argument("--check", action="store_true", help="run the checks, then exit")
    parser.add_argument("--once", action="store_true", help="one getUpdates round, then exit")
    parser.add_argument(
        "--poll-timeout", type=int, default=25, help="long-poll seconds (default 25)"
    )
    return parser


def main(
    argv: list[str] | None = None,
    settings: Settings | None = None,
    api: BotApi | None = None,
    env: Mapping[str, str] | None = None,
) -> int:
    args = _parser().parse_args(argv)
    resolved = settings if settings is not None else load_settings()
    if not resolved.bot_token:
        log.error("BOT_TOKEN is empty: put it into .env first")
        return 2
    reason = production_reason(resolved, os.environ if env is None else env)
    if reason is not None:
        log.error("refusing to run against the production database: %s", reason)
        return 2
    init_db(resolved)
    client = api if api is not None else BotClient(resolved.bot_token)
    try:
        return asyncio.run(run(args, resolved, client))
    except PollRefused as exc:
        log.error("%s", exc)
        return 2
    except TelegramError as exc:
        log.error("%s", exc)
        return 1
    except KeyboardInterrupt:
        log.info("stopped")
        return 0


if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)  # one line per poll otherwise
    sys.exit(main())
