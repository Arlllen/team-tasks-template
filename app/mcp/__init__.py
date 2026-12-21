"""The tracker as an MCP server (TT-45): `POST /mcp` inside the app, for agents.

`install_mcp(app, settings)` adds the route; `server.py` is the door (streamable
HTTP, stateless, bearer only), `tools.py` the fifteen tools over the service layer,
`contract.py` the `get_contract` answer. docs/API.md, MCP, is the contract.
"""

from __future__ import annotations

from fastapi import FastAPI
from starlette.routing import Route

from app.config import Settings
from app.mcp.server import MCP_PATH, McpEndpoint, build_server
from app.mcp.tools import ConfirmStore


def install_mcp(app: FastAPI, settings: Settings) -> None:
    """Route `/mcp` to the MCP endpoint; the confirm store lives on `app.state.mcp_confirms`."""
    confirms = ConfirmStore()
    app.state.mcp_confirms = confirms
    server = build_server(settings, lambda: app.state.notifier, confirms)
    # A plain Route over an ASGI app (not a Mount): `/mcp` itself, no redirect to `/mcp/`.
    app.router.routes.append(Route(MCP_PATH, McpEndpoint(server, settings)))
