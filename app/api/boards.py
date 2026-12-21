"""`GET /api/boards` (with open-task counts), `POST /api/boards` and (TT-104) the admin's
`PATCH` / `DELETE /api/boards/{slug}`: an admin's session or api token, a private board
seen by the session only (TT-106: a token's name check looks at the public boards),
`PUT /api/boards/{slug}/order` (the manual order of the board's tasks, TT-26) and
(TT-93) a private board's viewer list, `GET` / `PUT /api/boards/{slug}/viewers`: the
admin's session (`AdminUser` first: 403 for anybody else; the admin's api token does not
see the board: 404)."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Body, Request

from app.auth import AdminUser, BootstrapReader, CurrentUser, SeenBoards, by_bearer
from app.boards import (
    board_viewers,
    create_board,
    delete_board,
    list_boards,
    set_board_viewers,
    update_board,
    visible_board_ids,
)
from app.deps import Conn, no_params
from app.errors import bad_request
from app.ordering import reorder_board
from app.writes import check_fields

router = APIRouter(prefix="/api")

JsonObject = Annotated[dict[str, Any], Body()]


@router.get("/boards")
def boards(request: Request, user: BootstrapReader, conn: Conn) -> dict[str, Any]:
    no_params(request)
    return {"boards": list_boards(conn, visible_board_ids(conn, user, by_bearer(request)))}


@router.post("/boards", status_code=201)
def post_board(admin: AdminUser, seen: SeenBoards, conn: Conn, body: JsonObject) -> dict[str, str]:
    """An admin's session or api token; the duplicate-name check sees what the caller sees,
    so no answer to a token says a private board's name is taken (app/boards.py)."""
    check_fields(body, ("name",))
    return create_board(conn, admin, body.get("name"), seen)


@router.patch("/boards/{slug}")
def patch_board(
    admin: AdminUser, seen: SeenBoards, conn: Conn, slug: str, body: JsonObject
) -> dict[str, Any]:
    """Any of `name` (the slug stays), `load`, `after`: `{board}` (app/boards.py)."""
    return {"board": update_board(conn, admin, slug, body, seen)}


@router.delete("/boards/{slug}")
def delete_board_route(
    request: Request, admin: AdminUser, seen: SeenBoards, conn: Conn, slug: str
) -> dict[str, Any]:
    """A board with no task: `{deleted: {slug, name}}`; else 409 `board_in_use`."""
    no_params(request)
    return delete_board(conn, admin, slug, seen)


@router.get("/boards/{slug}/viewers")
def get_viewers(
    request: Request, admin: AdminUser, seen: SeenBoards, conn: Conn, slug: str
) -> dict[str, Any]:
    no_params(request)
    del admin
    return board_viewers(conn, slug, seen)


@router.put("/boards/{slug}/viewers")
def put_viewers(
    admin: AdminUser, seen: SeenBoards, conn: Conn, slug: str, body: JsonObject
) -> dict[str, Any]:
    check_fields(body, ("user_ids",))
    if "user_ids" not in body:
        raise bad_request("bad_request", "user_ids is required: the whole list, [] is nobody")
    return set_board_viewers(conn, admin, slug, body["user_ids"], seen)


@router.put("/boards/{slug}/order")
def put_board_order(
    _user: CurrentUser, seen: SeenBoards, conn: Conn, slug: str, body: JsonObject
) -> dict[str, list[int]]:
    """Any active user; no event, no notification (app/ordering.py)."""
    return {"ids": reorder_board(conn, slug, body, seen)}
