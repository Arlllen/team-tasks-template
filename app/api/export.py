"""`GET /api/export` - the redacted JSON dump, admins only (backups are fuller)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request

from app.auth import AdminUser, by_bearer
from app.backup import export_redacted
from app.boards import visible_board_ids
from app.deps import Conn, no_params

router = APIRouter(prefix="/api")


@router.get("/export")
def export(request: Request, admin: AdminUser, conn: Conn) -> dict[str, Any]:
    """TT-93: an admin's api token gets the public boards only, the session every one."""
    no_params(request)
    return export_redacted(conn, visible_board_ids(conn, admin, by_bearer(request)))
