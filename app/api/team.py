"""The team page (TT-107, app/team.py): `GET /api/team` and `PUT /api/team {text,
revision}` (`text: null` clears it: the team file answers again). An admin's session or
api token (`AdminUser`: anybody else 403 `forbidden` before any validation); a token reads
and writes the page as the kit carries it (its head before the first `## ` stays out)."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Body, Request

from app.auth import AdminUser, by_bearer
from app.deps import Conn, no_params
from app.team import save_team_page, team_page

router = APIRouter(prefix="/api")

JsonObject = Annotated[dict[str, Any], Body()]


@router.get("/team")
def get_team(request: Request, admin: AdminUser, conn: Conn) -> dict[str, Any]:
    no_params(request)
    del admin
    return {"team": team_page(conn, bearer=by_bearer(request))}


@router.put("/team")
def put_team(request: Request, admin: AdminUser, conn: Conn, body: JsonObject) -> dict[str, Any]:
    return {"team": save_team_page(conn, admin, body, bearer=by_bearer(request))}
