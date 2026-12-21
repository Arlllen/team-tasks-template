"""`GET /api/load` (TT-57, TT-64): the team's load, who carries what, per week.

Any active person. `from` and `to` (both `YYYY-MM-DD`, Kyiv days, both included, at
most 366 days apart) pick the period, the current week (Monday to Sunday) by
default; `all=1` gives TT-57's timeless answer (no `from` / `to` with it). A bad
period is 400 `bad_range`, any other parameter 400 `unknown_param`. The counting
rules live in app/load.py and docs/API.md (Load); the dashboard shows the answer
as a row of chips on the board that shows the load, the CLI as `tasks load`, the MCP as `get_load`.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request

from app import clock
from app.auth import CurrentUser, SeenBoards
from app.deps import Conn
from app.errors import bad_request
from app.load import load_period, team_load
from app.writes import check_params

router = APIRouter(prefix="/api")

LOAD_PARAMS = ("from", "to", "all")


def _all(value: str | None) -> bool:
    if value is None or value in ("", "0"):
        return False
    if value == "1":
        return True
    raise bad_request("bad_request", "all must be 0 or 1")


@router.get("/load")
def get_load(request: Request, _user: CurrentUser, seen: SeenBoards, conn: Conn) -> dict[str, Any]:
    query = request.query_params
    check_params([name for name, _ in query.multi_items()], LOAD_PARAMS)
    today = clock.team_today()
    period = load_period(
        today, start=query.get("from"), end=query.get("to"), every=_all(query.get("all"))
    )
    return team_load(conn, today, period, seen)
