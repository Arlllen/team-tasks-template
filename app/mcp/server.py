"""`POST /mcp`: the MCP door of the app (TT-45), streamable HTTP, stateless, JSON answers.

Built on the official `mcp` SDK's low-level `Server` and its streamable HTTP
transport, one fresh transport per request (the SDK's stateless mode with a
request-scoped task group: no session to keep across Railway redeploys, no SSE,
nothing to start in the app's lifespan). In front of it, in this order:

1. an `Origin` header (a browser page) -> 403 `forbidden`: this door is for agents;
2. no `Authorization` -> 401 `unauthorized` with `WWW-Authenticate: Bearer`, or
   403 `bearer_required` when a website session cookie came instead: bearer only;
3. the bearer resolved like the API's (`app.auth.lookup_api_token`: an active
   person's live api token), else 401;
4. any method but POST -> 405 (no SSE stream to open, no session to delete).

The tools run in a worker thread with their own DB connection
(`app/mcp/tools.py`); a write's notifications go out after the HTTP answer,
like the REST routes' BackgroundTasks. Each call is logged as the person's id,
the tool and the outcome, never the token or the arguments.

TT-58, the kit's version: `?kit=N` on the url (the kit's `.mcp.json`) or the
header `X-Team-Tasks-Kit: N` (the query wins when both are there). None sent,
or lower than `KIT_VERSION`, is a stale kit: `initialize`'s instructions start
with the stale paragraph (the initialization options are built per request,
the `Server` stays one), and every tool answer carries the short `kit` field.
Nothing is refused for it: a notice only.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

import anyio
from anyio.abc import TaskStatus
from mcp import types
from mcp.server.lowlevel import Server
from mcp.server.streamable_http import StreamableHTTPServerTransport
from mcp.server.transport_security import RequestBodyLimitMiddleware
from starlette.datastructures import Headers, QueryParams
from starlette.requests import cookie_parser
from starlette.responses import JSONResponse
from starlette.types import Receive, Scope, Send

from app import __version__, instance
from app.auth import COOKIE_NAME, lookup_api_token
from app.bot.kit import KIT_HEADER, KIT_QUERY, KIT_VERSION
from app.config import Settings
from app.db import connect
from app.errors import ApiError, error_body
from app.events import Notifier, _describe
from app.mcp.contract import KitState, stale_paragraph
from app.mcp.tools import TOOLS, ConfirmStore, ToolEnv, error_payload, error_result, run_tool
from app.users import User

log = logging.getLogger(__name__)

MCP_PATH = "/mcp"
USER_KEY = "team_tasks.user"
AFTER_KEY = "team_tasks.after_response"
KIT_KEY = "team_tasks.kit"
MAX_BODY_BYTES = 256 * 1024
# A kit version as sent: plain digits, at most six (anything else reads as none sent).
_KIT_DIGITS = 6

# `initialize`'s instructions after the instance's team words (TT-103: "The <TEAM_NAME>
# team's task tracker." / "The team's task tracker."), `instructions()`.
INSTRUCTIONS_BODY = (
    "task tracker. Call get_contract first: it says who your "
    "token acts for, the team, the boards, the statuses, the rules and the error shape, and "
    "it outranks anything you remember. Every write is recorded as your person's and "
    "notifies teammates in their name: do only what they asked. Pass the revision you read "
    "to update_task, a new idempotency_key to create_task / add_comment (the same one on a "
    "retry), and delete only through delete_task's confirm."
)


def read_kit(scope: Scope, headers: Headers, public_url: str) -> KitState:
    """The kit this request came with: `?kit=N`, else the `X-Team-Tasks-Kit` header (the
    query wins when both are there). A value that is not plain digits counts as none.
    `public_url` is this server's (TT-62: a stale kit's texts name its bootstrap)."""
    query = QueryParams(scope.get("query_string", b""))
    raw = query.get(KIT_QUERY) if KIT_QUERY in query else headers.get(KIT_HEADER)
    value = (raw or "").strip()
    yours = (
        int(value) if value.isdigit() and value.isascii() and len(value) <= _KIT_DIGITS else None
    )
    return KitState(yours, KIT_VERSION, public_url)


def instructions() -> str:
    """`initialize`'s instructions for a current kit: the team's words, then the body."""
    team = instance.team_values("en")["team"]
    return f"{team[:1].upper()}{team[1:]} {INSTRUCTIONS_BODY}"


def instructions_for(kit: KitState) -> str:
    """`initialize`'s instructions: a stale kit's start with the paragraph (TT-58)."""
    if not kit.stale:
        return instructions()
    return f"{stale_paragraph(kit.yours, kit.latest, kit.public_url)}\n\n{instructions()}"


def build_server(
    settings: Settings, notifier: Callable[[], Notifier], confirms: ConfirmStore
) -> Server[Any, Any]:
    server: Server[Any, Any] = Server(
        "team-tasks", version=__version__, instructions=instructions()
    )
    tools = [spec.tool() for spec in TOOLS]

    @server.list_tools()
    async def _list_tools() -> list[types.Tool]:
        return tools

    @server.call_tool(validate_input=False)
    async def _call_tool(name: str, arguments: dict[str, Any]) -> types.CallToolResult:
        request = server.request_context.request
        scope: dict[str, Any] = getattr(request, "scope", {}) or {}
        user = scope.get(USER_KEY)
        if not isinstance(user, User):  # never without the HTTP door; a guard, not a path
            return error_result(error_payload(ApiError(401, "unauthorized", "no person")))
        after: list[tuple[Callable[..., Any], tuple[Any, ...]]] = scope[AFTER_KEY]

        def defer(fn: Callable[..., Any], *args: Any) -> None:
            after.append((fn, args))

        kit = scope.get(KIT_KEY)
        env = ToolEnv(
            settings,
            user,
            notifier(),
            confirms,
            defer,
            kit if isinstance(kit, KitState) else None,
        )
        return await anyio.to_thread.run_sync(run_tool, env, name, arguments)

    return server


def _refusal(
    status: int, code: str, message: str, headers: dict[str, str] | None = None
) -> JSONResponse:
    return JSONResponse(error_body(code, message), status_code=status, headers=headers)


class McpEndpoint:
    """The ASGI app behind `/mcp` (a plain route: the other routes and the CSP are untouched)."""

    def __init__(self, server: Server[Any, Any], settings: Settings) -> None:
        self.server = server
        self.settings = settings
        self._limited = RequestBodyLimitMiddleware(self._serve, MAX_BODY_BYTES)

    def _lookup(self, token: str) -> User | None:
        conn = connect(self.settings.db_path)
        try:
            return lookup_api_token(conn, token)
        finally:
            conn.close()

    async def _person(self, headers: Headers) -> User | JSONResponse:
        """The token's owner, or the refusal to send."""
        header = headers.get("authorization")
        challenge = {"WWW-Authenticate": 'Bearer realm="team-tasks"'}
        if header is None:
            if COOKIE_NAME in cookie_parser(headers.get("cookie", "")):
                return _refusal(
                    403,
                    "bearer_required",
                    "this door takes an API token (Authorization: Bearer); "
                    "a website session does not open it",
                )
            return _refusal(
                401, "unauthorized", "Authorization: Bearer <your API token> required", challenge
            )
        scheme, _, value = header.partition(" ")
        if scheme.lower() != "bearer" or not value.strip():
            return _refusal(
                401, "unauthorized", "Authorization must be 'Bearer <token>'", challenge
            )
        user = await anyio.to_thread.run_sync(self._lookup, value.strip())
        invalid = {"WWW-Authenticate": 'Bearer realm="team-tasks", error="invalid_token"'}
        if user is None:
            return _refusal(
                401,
                "unauthorized",
                "invalid or revoked API token: get a fresh agent kit (the website's gear, "
                "or /agents in the bot)",
                invalid,
            )
        if not user.is_active:
            return _refusal(401, "unauthorized", f"user is {user.state}, not active", invalid)
        return user

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            return
        headers = Headers(scope=scope)
        if headers.get("origin") is not None:
            refusal = _refusal(
                403, "forbidden", "a browser page cannot call this door; it is for agents"
            )
            await refusal(scope, receive, send)
            return
        person = await self._person(headers)
        if isinstance(person, JSONResponse):
            await person(scope, receive, send)
            return
        if scope["method"] != "POST":
            refusal = _refusal(
                405, "method_not_allowed", "POST JSON-RPC here", headers={"Allow": "POST"}
            )
            await refusal(scope, receive, send)
            return
        # The version the client negotiated rides on every request after `initialize`.
        version = headers.get("mcp-protocol-version", "none (initialize)")
        kit = read_kit(scope, headers, self.settings.public_url)
        log.info("mcp: user #%d, protocol %s, kit %s", person.id, version, kit.describe())
        after: list[tuple[Callable[..., Any], tuple[Any, ...]]] = []
        scoped = {**scope, USER_KEY: person, AFTER_KEY: after, KIT_KEY: kit}
        await self._limited(scoped, receive, send)
        for fn, args in after:  # the answer is out: now the notifications
            try:
                await anyio.to_thread.run_sync(fn, *args)
            except Exception as exc:  # the text redacted (a URL can carry the bot token)
                log.error(
                    "mcp: a deferred delivery failed (%s); the retry loop takes it", _describe(exc)
                )

    async def _serve(self, scope: Scope, receive: Receive, send: Send) -> None:
        """One request, one transport: the SDK's stateless mode on a request-scoped task group.
        The initialization options are this request's: a stale kit's instructions differ."""
        transport = StreamableHTTPServerTransport(
            mcp_session_id=None, is_json_response_enabled=True, event_store=None
        )
        options = self.server.create_initialization_options()
        kit = scope.get(KIT_KEY)
        if isinstance(kit, KitState) and kit.stale:
            options = options.model_copy(update={"instructions": instructions_for(kit)})

        async def run_server(*, task_status: TaskStatus[None] = anyio.TASK_STATUS_IGNORED) -> None:
            async with transport.connect() as (read_stream, write_stream):
                task_status.started()
                await self.server.run(read_stream, write_stream, options, stateless=True)

        async with anyio.create_task_group() as group:
            await group.start(run_server)
            try:
                await transport.handle_request(scope, receive, send)
            finally:
                with anyio.CancelScope(shield=True):
                    await transport.terminate()
