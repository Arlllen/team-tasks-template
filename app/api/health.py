"""`GET /health` - liveness plus a DB round trip. No auth.

`version` is the deployed git sha on Railway (`RAILWAY_GIT_COMMIT_SHA`), "dev"
elsewhere, so a live check shows which commit is actually serving.
"""

from __future__ import annotations

import logging
import sqlite3

from fastapi import APIRouter
from fastapi.responses import JSONResponse

from app.db import connect
from app.deps import SettingsDep
from app.startup import build_version

log = logging.getLogger(__name__)

router = APIRouter()


@router.get("/health")
def health(settings: SettingsDep) -> JSONResponse:
    db = "ok"
    try:
        conn = connect(settings.db_path)
        try:
            conn.execute("SELECT COUNT(*) FROM schema_version").fetchone()
        finally:
            conn.close()
    except sqlite3.Error:
        log.exception("health: database check failed")
        db = "error"
    ok = db == "ok"
    return JSONResponse(
        {"ok": ok, "version": build_version(), "db": db}, status_code=200 if ok else 503
    )
