"""`GET /api/agent-kit`: the agent kit from the website (TT-32), with the key inside (TT-41).

The same zip the bot's `/agents` sends, built by the same functions
(`app.bot.kit`, rendered with `PUBLIC_URL`): one builder, two doors. Any
active user, session or bearer. With a SESSION (the person on the website)
the zip carries a fresh api token of theirs in `tasks.config.json` (label
`kit`, counted in the website's five an hour together with `POST
/api/me/api-token`, 429 with `Retry-After` past them), so the kit works as is.
With a BEARER (an agent refreshing its kit) nothing is minted: a bearer never
mints another bearer (TT-32) and never gets its own secret back, so the config
says `"token": null`. The sources are read first: a kit missing on the server
mints nothing. Built at request time, never cached.

`GET /api/agent-kit/files` (TT-58): the same kit as JSON for `tasks upgrade`,
`{"kit": KIT_VERSION, "files": {name: text}}` in the zip's order, the two configs
rendered with `"token": null` and no header (the CLI puts back the key it
already holds). Session or bearer; nothing is minted, so no hourly ceiling. The
texts are those of a kit that keeps its key (`?with_key=0`: of one without).

`GET /agent-kit/bootstrap.mjs` (TT-62): the bootstrap, a zero-dependency Node script
that does `tasks upgrade`'s work for a kit whose CLI cannot (a kit from before
versions, a broken one). Public, no auth: it holds no secret and reads the key from
the kit it runs in. Read at request time from agent-kit/bootstrap.mjs, never cached.
"""

from __future__ import annotations

import logging
import sqlite3

from fastapi import APIRouter, Request, Response
from fastapi.responses import JSONResponse

from app.api.me import WEB_CEILING_LABELS, WEB_TOKENS_PER_HOUR
from app.auth import CurrentUser, by_bearer, create_api_token_limited
from app.bot.kit import (
    BOOTSTRAP_PATH,
    KIT_FILENAME,
    KIT_TOKEN_LABEL,
    KIT_VERSION,
    KitOwner,
    KitSources,
    kit_texts,
    read_bootstrap,
    read_kit_sources,
    render_agent_kit,
)
from app.deps import Conn, SettingsDep, no_params
from app.errors import ApiError, bad_request
from app.writes import check_params

log = logging.getLogger(__name__)

router = APIRouter(prefix="/api")
# TT-62: outside /api, a file the server hands out to anyone
bootstrap_router = APIRouter()


FILES_PARAMS = ("with_key",)


def _sources(conn: sqlite3.Connection) -> KitSources:
    """The kit's sources, or 500 `kit_unavailable` (read before anything is minted)."""
    try:
        return read_kit_sources(conn=conn)
    except OSError:
        log.exception("agent kit sources are missing")
        raise ApiError(
            500, "kit_unavailable", "the agent kit is missing on the server; tell the admin"
        ) from None


@router.get("/agent-kit")
def agent_kit(user: CurrentUser, request: Request, conn: Conn, settings: SettingsDep) -> Response:
    no_params(request)  # before a token is minted
    sources = _sources(conn)
    token: str | None = None
    if not by_bearer(request):
        token, _ = create_api_token_limited(
            conn, user.id, KIT_TOKEN_LABEL, WEB_TOKENS_PER_HOUR, WEB_CEILING_LABELS
        )
        log.info("user #%d created an api token for an agent kit on the website", user.id)
    content = render_agent_kit(sources, settings.public_url, KitOwner.of(user), token)
    return Response(
        content,
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="{KIT_FILENAME}"',
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get("/agent-kit/files")
def agent_kit_files(
    user: CurrentUser,
    request: Request,
    conn: Conn,
    settings: SettingsDep,
    with_key: str | None = None,
) -> JSONResponse:
    check_params([name for name, _ in request.query_params.multi_items()], FILES_PARAMS)
    keyed = (with_key or "1").strip()
    if keyed not in ("0", "1"):
        raise bad_request("bad_request", "with_key must be 0 or 1")
    sources = _sources(conn)
    texts = kit_texts(sources, settings.public_url, KitOwner.of(user), None, with_key=keyed == "1")
    log.info("user #%d fetched the agent kit's files (kit %d)", user.id, KIT_VERSION)
    return JSONResponse(
        {"kit": KIT_VERSION, "files": dict(texts)}, headers={"Cache-Control": "no-store"}
    )


@bootstrap_router.get(BOOTSTRAP_PATH)
def agent_kit_bootstrap() -> Response:
    try:
        text = read_bootstrap()
    except OSError:
        log.exception("the agent kit bootstrap is missing")
        raise ApiError(
            500, "kit_unavailable", "the agent kit is missing on the server; tell the admin"
        ) from None
    return Response(
        text,
        media_type="text/javascript",
        headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"},
    )
