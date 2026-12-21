"""The admin routes: the people and the allowlist (TT-68) and an on-demand backup (TT-06).

TT-68: `GET /people`, `POST /allowlist`, `POST /approve`, `PATCH /people/{id}`,
`POST /remove`, `GET /log`, for an admin's own api token or website session
(`AdminUser`: 401 without one, 403 `forbidden` "admin role required" for a member,
before any validation); never the import night's bootstrap bearer, so the trail always
names the person who acted. The acts and their trail are app/admin.py's; these routes
validate the request, call it and answer. The one message anybody gets is
`access.approved`, to a person let in now, in their language, after the commit (a
BackgroundTask through the app's notifier, at most once, not the task-keyed outbox);
`told` says it was scheduled. No answer carries a phone or a Telegram id.

TT-82: `GET /notifications` reads the outbox for an admin (`AdminUser`, app/admin.py
`notifications`): who got how many messages, what failed or waits; nothing written.

TT-81: `PUT /avatars/{id}` puts a photo by hand (a JPEG body) and pins it, for a
person whose privacy hides their photo from bots; `DELETE /avatars/{id}` takes it off
and lets the bot's check fetch again (`AdminUser`, app/avatars.py).

TT-103: the manual backup takes an admin's session or api token, or the import night's
bootstrap bearer `ADMIN_API_TOKEN` (`BackupCaller`, app/auth.py). The Monday import has
no HTTP door at all (owner, 2026-09-25: "one must touch the development repo, not just
run a command"): `POST /api/admin/import` is gone, a re-run is
scripts/admin.py `import --plan FILE`, run where the repo is (docs/OPERATIONS.md,
"Monday import").
"""

from __future__ import annotations

import asyncio
import logging
import re
from typing import Annotated, Any

from fastapi import APIRouter, BackgroundTasks, Body, Request

from app.admin import (
    LOG_LIMIT,
    LOG_LIMIT_MAX,
    NOTIFY_DAYS,
    NOTIFY_DAYS_MAX,
    admin_log,
    allow,
    allowlist_entries,
    approve,
    attach_microsoft,
    mask_entry,
    notifications,
    people,
    person_json,
    remove,
    set_role,
)
from app.auth import AdminUser, BackupCaller, by_bearer
from app.avatars import forget_avatar, pin_avatar
from app.backup import write_manual_backup
from app.boards import visible_board_ids
from app.bot.avatars import JPEG_MAGIC
from app.bot.avatars import MAX_BYTES as AVATAR_MAX_BYTES
from app.bot.i18n import t
from app.bot.keyboards import get_link_keyboard
from app.bot.language import user_lang
from app.db import MAX_ROW_ID, is_row_id
from app.deps import Conn, NotifierDep, SettingsDep, no_params
from app.errors import ApiError, bad_request
from app.events import MarkupNotifier, Notifier
from app.users import User
from app.writes import check_fields, check_params

log = logging.getLogger(__name__)

router = APIRouter(prefix="/api/admin")

JsonObject = Annotated[dict[str, Any], Body()]

_ID_RE = re.compile(r"[0-9]+")


def _tell(notifier: Notifier, person: User) -> None:
    """`access.approved` to a person let in now (the bot's /approve sends the same);
    at most once, never retried; a failure is logged by its type only."""
    lang = user_lang(person)
    text = t(lang, "access.approved")
    try:
        if isinstance(notifier, MarkupNotifier):  # TT-100: with "Get my sign-in link"
            notifier.send_markup(person, text, get_link_keyboard(lang))
        else:
            notifier.send(person, text)
    except Exception as exc:  # a lost message must not surface anywhere else
        log.warning("admin: could not tell user #%d they are in: %s", person.id, type(exc).__name__)


def _told(background: BackgroundTasks, notifier: Notifier, person: User | None) -> bool:
    if person is None or person.telegram_id is None:
        return False
    background.add_task(_tell, notifier, person)
    return True


def _person(conn: Conn, person: User | None) -> dict[str, Any] | None:
    return person_json(conn, person.id) if person is not None else None


def _user_id(body: dict[str, Any]) -> int:
    value = body.get("user_id")
    if not is_row_id(value):
        raise bad_request("bad_request", "user_id: a positive integer, the person's id")
    return value


def _path_id(raw: str) -> int:
    """A path id that is not an integer SQLite can hold names nobody (404)."""
    if _ID_RE.fullmatch(raw) and len(raw) <= 19 and int(raw) <= MAX_ROW_ID:
        return int(raw)
    raise ApiError(404, "not_found", f"user {raw[:40]!r} not found")


@router.get("/people")
def get_people(request: Request, _admin: AdminUser, conn: Conn) -> dict[str, Any]:
    """Everyone in the users table (strangers too) and the allowlist."""
    no_params(request)
    return {"people": people(conn), "allowlist": allowlist_entries(conn)}


@router.post("/allowlist")
def post_allowlist(
    admin: AdminUser,
    conn: Conn,
    body: JsonObject,
    notifier: NotifierDep,
    background: BackgroundTasks,
) -> dict[str, Any]:
    """`{entry, name?}`: the entry goes on the allowlist; a person waiting with it is in
    now and told; with `name` (a username entry) and nobody holding it, a pending
    teammate is made. A repeat answers `added: false` and writes nothing."""
    check_fields(body, ("entry", "name"))
    done = allow(conn, admin, body.get("entry"), body.get("name"))
    return {
        "entry": done.entry,
        "added": done.added,
        "person": _person(conn, done.person),
        "admitted": done.admitted,
        "created": done.created,
        "restored": done.restored,
        "told": _told(background, notifier, done.tell),
    }


@router.post("/approve")
def post_approve(
    admin: AdminUser,
    conn: Conn,
    settings: SettingsDep,
    body: JsonObject,
    notifier: NotifierDep,
    background: BackgroundTasks,
) -> dict[str, Any]:
    """`{user_id}`: a person who wrote to the bot or signed in with Microsoft (waiting, or
    removed) is in now, and told when in the bot. TT-102: `{user_id, as_user_id}` moves a
    waiting Microsoft sign-up's account onto the teammate `as_user_id` instead (app/admin.py
    `attach_microsoft`): `person` is the teammate, `merged` the waiting row taken out."""
    check_fields(body, ("user_id", "as_user_id"))
    if "as_user_id" in body:
        into = body["as_user_id"]
        if not is_row_id(into):
            raise bad_request("bad_request", "as_user_id: a positive integer, the teammate's id")
        attached = attach_microsoft(conn, settings, admin, _user_id(body), into)
        return {
            "person": _person(conn, attached.person),
            "changed": True,
            "told": False,
            "merged": _person(conn, attached.merged),
        }
    done = approve(conn, admin, _user_id(body))
    return {
        "person": _person(conn, done.person),
        "changed": done.changed,
        "told": _told(background, notifier, done.tell),
    }


@router.patch("/people/{user_id}")
def patch_person(
    admin: AdminUser, conn: Conn, settings: SettingsDep, user_id: str, body: JsonObject
) -> dict[str, Any]:
    """`{role}`: an active person becomes an admin or a member (never your own role)."""
    check_fields(body, ("role",))
    if "role" not in body:
        raise bad_request("bad_request", "role is required: admin or member")
    done = set_role(conn, settings, admin, _path_id(user_id), body["role"])
    return {"person": _person(conn, done.person), "changed": done.changed}


@router.post("/remove")
def post_remove(
    request: Request, admin: AdminUser, conn: Conn, settings: SettingsDep, body: JsonObject
) -> dict[str, Any]:
    """`{user_id, dry_run?}`: the person is taken out of the team (disabled, their
    allowlist entries gone, their tasks keep them); nobody is told. `dry_run: true`
    answers what would happen and writes nothing."""
    check_fields(body, ("user_id", "dry_run"))
    dry_run = body.get("dry_run", False)
    if not isinstance(dry_run, bool):
        raise bad_request("bad_request", "dry_run: true or false")
    seen = visible_board_ids(conn, admin, by_bearer(request))  # TT-93: the count's boards
    done = remove(conn, settings, admin, _user_id(body), dry_run=dry_run, seen=seen)
    entries = [mask_entry(entry) for entry in done.entries]
    person = _person(conn, done.person)
    if dry_run:
        return {
            "would_change": done.changed,
            "person": person,
            "entries": entries,
            "open_tasks": done.open_tasks,
            "in_env": list(done.in_env),
            "written": False,
        }
    return {
        "person": person,
        "changed": done.changed,
        "entries_removed": entries if done.changed else [],
        "open_tasks": done.open_tasks,
        "in_env": list(done.in_env),
    }


def _count(raw: str | None, name: str, default: int, high: int) -> int:
    """A query parameter that is a whole number from 1 to `high` (`default` when left out)."""
    if raw is None:
        return default
    if not _ID_RE.fullmatch(raw) or len(raw) > 3 or not 1 <= int(raw) <= high:
        raise bad_request("bad_request", f"{name} must be a whole number from 1 to {high}")
    return int(raw)


@router.get("/log")
def get_log(request: Request, _admin: AdminUser, conn: Conn) -> dict[str, Any]:
    """The trail of the admin acts, newest first (`limit` 1-200, 50 by default)."""
    params = request.query_params
    check_params([name for name, _ in params.multi_items()], ("limit",))
    return {"log": admin_log(conn, _count(params.get("limit"), "limit", LOG_LIMIT, LOG_LIMIT_MAX))}


@router.get("/notifications")
def get_notifications(request: Request, admin: AdminUser, conn: Conn) -> dict[str, Any]:
    """The bot's last Kyiv days from the outbox (`days` 1-30, 7 by default; `user` one
    person's; `limit` 1-200 recent rows, 50 by default)."""
    params = request.query_params
    check_params([name for name, _ in params.multi_items()], ("days", "user", "limit"))
    days = _count(params.get("days"), "days", NOTIFY_DAYS, NOTIFY_DAYS_MAX)
    limit = _count(params.get("limit"), "limit", LOG_LIMIT, LOG_LIMIT_MAX)
    raw = params.get("user")
    user_id = None
    if raw is not None:
        if not _ID_RE.fullmatch(raw) or len(raw) > 19 or not 1 <= int(raw) <= MAX_ROW_ID:
            raise bad_request("bad_request", "user must be a person's id, a whole number")
        user_id = int(raw)
    seen = visible_board_ids(conn, admin, by_bearer(request))  # TT-93: a token, the public
    return notifications(conn, days=days, user_id=user_id, limit=limit, seen=seen)


@router.api_route(
    "/import", methods=["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE"], include_in_schema=False
)
def import_gone() -> None:
    """TT-68: the Monday import has no HTTP door; its route and its request handling are
    gone. This path answers 404 to every caller and method, as an unknown API path
    does (without it a POST would get the 405 of the dashboard's static mount at `/`),
    and says where the import runs now. No auth, no body read, nothing imported."""
    raise ApiError(
        404,
        "not_found",
        "the Monday import has no HTTP door: it runs from the repo (scripts/admin.py import)",
    )


def _active_person(conn: Conn, raw: str) -> int:
    user_id = _path_id(raw)
    row = conn.execute("SELECT state FROM users WHERE id = ?", (user_id,)).fetchone()
    if row is None or row["state"] != "active":
        raise ApiError(404, "not_found", f"no active user {user_id}")
    return user_id


@router.put("/avatars/{user_id}")
async def put_avatar(
    request: Request, admin: AdminUser, conn: Conn, settings: SettingsDep, user_id: str
) -> dict[str, Any]:
    target = _active_person(conn, user_id)
    image = await request.body()
    if len(image) > AVATAR_MAX_BYTES:
        raise bad_request("too_large", f"a photo is at most {AVATAR_MAX_BYTES} bytes")
    if not image.startswith(JPEG_MAGIC):
        raise bad_request("bad_request", "the body must be a JPEG")
    await asyncio.to_thread(pin_avatar, conn, settings, target, image)
    log.info("admin: user #%d pinned a photo of user #%d", admin.id, target)
    return {"user_id": target, "has_avatar": True, "pinned": True}


@router.delete("/avatars/{user_id}")
def delete_avatar(
    admin: AdminUser, conn: Conn, settings: SettingsDep, user_id: str
) -> dict[str, Any]:
    target = _active_person(conn, user_id)
    forget_avatar(conn, settings, target)
    log.info("admin: user #%d took the photo of user #%d off", admin.id, target)
    return {"user_id": target, "has_avatar": False, "pinned": False}


@router.post("/backup")
async def post_backup(_admin: BackupCaller, settings: SettingsDep) -> dict[str, str]:
    """Write a full backup image now; answers its file name in `DATA_DIR/backups/`."""
    path = await asyncio.to_thread(write_manual_backup, settings)
    return {"file": path.name}
