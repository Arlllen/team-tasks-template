"""`GET /api/search` and `GET /api/tasks/{id}/links` (TT-21): find for agents.

Any active person. The search answers `{total, hits}` over every task, Done ones
included by default (the history is the point); the rules live in app/search.py and
docs/API.md (Search). A task's links: its description's and its comments' links and
Monday file names from the link index (app/links.py), oldest first. The MCP's
`search_tasks` / `get_task_links` and the CLI's `tasks find` / `tasks links` answer
from the same functions.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request

from app.api.tasks import parse_task_id
from app.auth import CurrentUser, SeenBoards
from app.deps import Conn, no_params
from app.links import load_links
from app.search import SEARCH_PARAMS, parse_search, search
from app.tasks import require_task
from app.writes import check_params

router = APIRouter(prefix="/api")


@router.get("/search")
def get_search(request: Request, user: CurrentUser, seen: SeenBoards, conn: Conn) -> dict[str, Any]:
    params = request.query_params
    check_params([name for name, _ in params.multi_items()], SEARCH_PARAMS)
    return search(conn, parse_search(conn, user, dict(params), seen)).answer()


@router.get("/tasks/{task_id}/links")
def get_task_links(
    request: Request, _user: CurrentUser, seen: SeenBoards, conn: Conn, task_id: str
) -> dict[str, Any]:
    no_params(request)
    tid = parse_task_id(task_id)
    require_task(conn, tid, seen)
    return {"task_id": tid, "links": load_links(conn, tid)}
