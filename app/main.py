"""App factory. `create_app()` wires settings, the notifier, routers and static files
(TT-67: and Teams, the second notification outlet, when it is configured).

There is no module-level app object: importing this module reads no
environment. Run it with `python -m app` (see app/__main__.py) or
`uvicorn --factory app.main:create_app`.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import AsyncIterator

from fastapi import FastAPI
from fastapi.middleware.gzip import GZipMiddleware
from starlette.datastructures import MutableHeaders
from starlette.middleware.gzip import DEFAULT_EXCLUDED_CONTENT_TYPES
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app import __version__, auth_routes, instance, microsoft_routes
from app.api import ROUTERS
from app.attachments import OOXML_TYPES, after_backup
from app.backup import backup_loop, write_backup
from app.bot.kit import KIT_HEADER, KIT_VERSION
from app.bot.setup import install_bot
from app.config import Settings, load_settings
from app.dashboard import dashboard_files
from app.db import init_db
from app.errors import install_error_handlers
from app.events import LogNotifier, Notifier, delivery_loop
from app.logs import install_log_redaction
from app.mcp import install_mcp
from app.search import start_search
from app.startup import prepare_startup
from app.teams.setup import install_teams
from app.teams.transport import TeamsTransport

log = logging.getLogger(__name__)

GZIP_MIN_BYTES = 1024
# Files that are compressed already (TT-20a: a PDF, an office file, an iPhone photo) are
# sent as they are, like the images, zips and videos Starlette leaves alone: gzip would
# only spend the server's CPU.
GZIP_EXCLUDED = (
    *DEFAULT_EXCLUDED_CONTENT_TYPES,
    "application/pdf",
    "image/heic",
    *OOXML_TYPES.values(),
)


class KitHeaderMiddleware:
    """TT-58: every response says the kit version the server hands out today,
    `X-Team-Tasks-Kit: N` (the REST API, the dashboard's files, the bot's webhook and
    the MCP door alike), so a client holding an older kit can tell. A plain ASGI
    middleware: it only adds a header to the response's start, nothing is buffered.
    The one response it cannot reach, an unhandled error's 500 (Starlette sends it from
    its outermost layer), carries the header from its handler (app/errors.py)."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def send_with_kit(message: Message) -> None:
            if message["type"] == "http.response.start":
                message.setdefault("headers", [])
                MutableHeaders(scope=message)[KIT_HEADER] = str(KIT_VERSION)
            await send(message)

        await self.app(scope, receive, send_with_kit)


def create_app(
    settings: Settings | None = None,
    notifier: Notifier | None = None,
    teams_transport: TeamsTransport | None = None,
) -> FastAPI:
    """`teams_transport` (TT-67): what Teams cards go through when the TEAMS_* settings
    are set (the tests' fake); without it the settings decide (app/teams/setup.py)."""
    resolved = settings if settings is not None else load_settings()
    instance.configure(resolved)  # TT-103: the instance's names, bot and clock, first

    @contextlib.asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        install_log_redaction()
        prepare_startup(resolved)
        await asyncio.to_thread(init_db, resolved)
        log.info("database ready at %s", resolved.db_path)
        # TT-21: the search's FTS5 index (never a migration); one line names the engine.
        await asyncio.to_thread(start_search, resolved)
        try:
            await asyncio.to_thread(write_backup, resolved)
        except Exception:
            log.exception("startup backup failed; the app keeps running")
        # TT-20a: the files' sweep (the 30-day trash, bytes without a row, unfinished
        # uploads) and the storage line; again after each nightly backup.
        try:
            await asyncio.to_thread(after_backup, resolved)
        except Exception:
            log.exception("the files' sweep failed; the app keeps running")
        backup_task = asyncio.create_task(backup_loop(resolved), name="nightly-backup")
        # TT-42: the notification outbox's retries run next to the nightly backup.
        delivery_task = asyncio.create_task(
            delivery_loop(resolved.db_path, lambda: _app.state.notifier, resolved.public_url),
            name="notification-retries",
        )
        try:
            yield
        finally:
            for task in (backup_task, delivery_task):
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task

    app = FastAPI(title="Team Tasks", version=__version__, lifespan=lifespan)
    app.state.settings = resolved
    app.state.notifier = notifier if notifier is not None else LogNotifier()
    install_error_handlers(app)
    # TT-17 review: a board's list after the Monday import is ~100 KB of JSON
    # every 30 s per open tab; gzip takes it to a sixth. Responses under 1 KB
    # and images (the avatars) are sent as they are; every header a route sets
    # (the CSP, Cache-Control, ETag) passes through unchanged.
    app.add_middleware(
        GZipMiddleware, minimum_size=GZIP_MIN_BYTES, exclude_content_types=GZIP_EXCLUDED
    )
    app.add_middleware(KitHeaderMiddleware)  # TT-58, outside the gzip: every response
    for router in ROUTERS:
        app.include_router(router)
    app.include_router(auth_routes.router)
    app.include_router(microsoft_routes.router)  # TT-102: 404 while MS_* are not set
    install_bot(app, resolved)
    # TT-67: after the bot, so a router wraps the notifier the bot put in place.
    install_teams(app, resolved, teams_transport)
    # TT-45: the MCP door for agents, `POST /mcp` (bearer only; app/mcp/).
    install_mcp(app, resolved)
    # Last, so every API route above wins over the static catch-all at "/":
    # the dashboard (app/static/, TT-02) with pinned types and cache headers.
    app.mount("/", dashboard_files(), name="static")
    return app
