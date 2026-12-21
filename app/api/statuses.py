"""The statuses (TT-38a): `GET /api/statuses`, `POST /api/statuses` (any active person),
`PATCH /api/statuses/{id}` and `DELETE /api/statuses/{id}?into=<id>` (an admin).

The rules and the writes are app/statuses.py's; these routes read the request, call it
and answer. `AdminUser` (TT-68): a member's token or session gets 403 `forbidden` "admin
role required" before any validation. A delete's sweep notifies nobody; the admin's own
held changes it released go out after the commit (`DispatcherDep`, a BackgroundTask).
"""

from __future__ import annotations

import re
from typing import Annotated, Any

from fastapi import APIRouter, Body, Request
from fastapi.responses import JSONResponse

from app.auth import AdminUser, CurrentUser, SeenBoards, session_user
from app.db import MAX_ROW_ID
from app.deps import Conn, DispatcherDep, no_params
from app.errors import bad_request, not_found
from app.statuses import create_status, delete_status, list_statuses, update_status
from app.writes import check_params

router = APIRouter(prefix="/api")

JsonObject = Annotated[dict[str, Any], Body()]

_ID_RE = re.compile(r"[0-9]{1,19}")


def _id(raw: str) -> int | None:
    if _ID_RE.fullmatch(raw) and 0 < int(raw) <= MAX_ROW_ID:
        return int(raw)
    return None


def _path_id(raw: str) -> int:
    """A path id that is not an id SQLite can hold names no status (404)."""
    status_id = _id(raw)
    if status_id is None:
        raise not_found(f"status {raw[:40]!r}")
    return status_id


@router.get("/statuses")
def get_statuses(
    request: Request, _user: CurrentUser, seen: SeenBoards, conn: Conn
) -> dict[str, Any]:
    """Every status in the list's order, each with the number of tasks holding it."""
    no_params(request)
    return {"statuses": list_statuses(conn, seen)}


@router.post("/statuses")
def post_status(user: CurrentUser, seen: SeenBoards, conn: Conn, body: JsonObject) -> JSONResponse:
    """`{name, color, closes?}`: 201 `{status, created: true}`; the same name, colour and
    kind already there: 200 `{status, created: false}`, nothing written."""
    status, created = create_status(conn, user, body, seen=seen)
    return JSONResponse({"status": status, "created": created}, status_code=201 if created else 200)


@router.patch("/statuses/{status_id}")
def patch_status(
    request: Request,
    admin: AdminUser,
    seen: SeenBoards,
    conn: Conn,
    status_id: str,
    body: JsonObject,
) -> dict[str, Any]:
    """Any of `name`, `color`, `closes` (a custom status), `after` (any): `{status}`.
    TT-93: `closes` from the admin's session only (a token 403 `session_required`, every
    status alike: an in-use refusal would say a hidden task holds it)."""
    if "closes" in body:
        session_user(request, admin)
    return {"status": update_status(conn, admin, _path_id(status_id), body, seen=seen)}


@router.delete("/statuses/{status_id}")
def delete_status_route(
    request: Request,
    admin: AdminUser,
    seen: SeenBoards,
    conn: Conn,
    dispatcher: DispatcherDep,
    status_id: str,
) -> dict[str, Any]:
    """`into` (a status id) is required while tasks hold the status: `{deleted, moved,
    into}`. TT-93: the admin's session only (a token 403 `session_required`, used or not)."""
    session_user(request, admin)
    params = request.query_params
    check_params([name for name, _ in params.multi_items()], ("into",))
    raw = params.get("into")
    into: int | None = None
    if raw is not None:
        into = _id(raw.strip())
        if into is None:
            raise bad_request("bad_status", "into: the id of the status the tasks move to")
    return delete_status(conn, admin, _path_id(status_id), into, dispatcher=dispatcher, seen=seen)
