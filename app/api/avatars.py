"""`GET /avatars/{user_id}`: a person's Telegram profile photo (TT-14).

Any active user may see it (bearer token or session, like `/api`; 401
otherwise). 404 when nobody has that id, the person is not active (any more),
or has no stored photo (`users.has_avatar`, the flag the dashboard reads before
asking). The photo is
private to the team, so a browser may keep it for an hour but a shared cache
may not.
"""

from __future__ import annotations

import re

from fastapi import APIRouter
from fastapi.responses import FileResponse

from app.auth import CurrentUser
from app.avatars import avatar_path
from app.db import MAX_ROW_ID
from app.deps import Conn, SettingsDep
from app.errors import not_found

router = APIRouter()

CACHE_CONTROL = "private, max-age=3600"
_ID_RE = re.compile(r"[1-9][0-9]{0,18}")


@router.get("/avatars/{user_id}")
def avatar(_user: CurrentUser, conn: Conn, settings: SettingsDep, user_id: str) -> FileResponse:
    if not _ID_RE.fullmatch(user_id) or int(user_id) > MAX_ROW_ID:
        raise not_found("avatar")
    uid = int(user_id)
    row = conn.execute("SELECT has_avatar, state FROM users WHERE id = ?", (uid,)).fetchone()
    path = avatar_path(settings, uid)
    if row is None or row["state"] != "active" or not row["has_avatar"] or not path.is_file():
        raise not_found("avatar")
    return FileResponse(
        path,
        media_type="image/jpeg",
        headers={"Cache-Control": CACHE_CONTROL, "X-Content-Type-Options": "nosniff"},
    )
