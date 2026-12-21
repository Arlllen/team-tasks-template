"""Assignee photos (TT-14): where they live, who has one, when the bot checks again.

The bot fetches a person's Telegram profile photo (app/bot/avatars.py) and
keeps it as `DATA_DIR/avatars/<user id>.jpg`. Two columns of `users`
(migration 11) go with it: `has_avatar` (the file is there now) and
`avatar_updated_at` (when the bot last asked Telegram, photo or not; it asks
once a day, and every ten minutes while it has no photo of the person).
`GET /avatars/<user id>` (app/api/avatars.py) serves the file; `has_avatar`
rides on every User and on a task's people, so the dashboard asks for a photo
only when there is one.

Invariant: `has_avatar = 1` only while the file exists. `save_avatar()` writes
the file before setting the flag; `forget_avatar()` clears the flag before
the file goes. The files are not in the backup image (they can be fetched
again); the image lists their names (app/backup.py).

A photo an admin put by hand (`PUT /api/admin/avatars/<id>`, TT-81: for a person
whose privacy hides their photo from bots) is pinned: `<id>.pinned` next to it,
and the bot's check never replaces or removes it. `DELETE` on that route, or the
person leaving `active`, takes the photo and the pin off.
"""

from __future__ import annotations

import re
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

from app.config import Settings
from app.db import to_iso

REFRESH_EVERY = timedelta(days=1)  # a photo is stored: is it still the same one?
# No photo stored (none set, hidden from non-contacts, or a failed fetch): the person
# may be opening the privacy setting right now, so their first message ten minutes
# after the check asks again (TT-51).
REFRESH_EVERY_MISSING = timedelta(minutes=10)
AVATAR_SUFFIX = ".jpg"
PIN_SUFFIX = ".pinned"
# `<user id>.jpg` exactly: ASCII digits, no leading zero (the temp file of a
# write in progress, `<id>.jpg.tmp`, never matches).
_NAME_RE = re.compile(r"[1-9][0-9]{0,18}\.jpg")


def avatar_path(settings: Settings, user_id: int) -> Path:
    return settings.avatars_dir / f"{user_id}{AVATAR_SUFFIX}"


def pin_path(settings: Settings, user_id: int) -> Path:
    return settings.avatars_dir / f"{user_id}{PIN_SUFFIX}"


def is_pinned(settings: Settings, user_id: int) -> bool:
    return pin_path(settings, user_id).is_file()


def avatar_names(avatars_dir: Path) -> list[str]:
    """The photo files on the volume, in user id order (what the backup image lists)."""
    if not avatars_dir.is_dir():
        return []
    names = [p.name for p in avatars_dir.iterdir() if _NAME_RE.fullmatch(p.name) and p.is_file()]
    return sorted(names, key=lambda name: int(name.removesuffix(AVATAR_SUFFIX)))


def claim_refresh(conn: sqlite3.Connection, user_id: int, now: datetime | None = None) -> bool:
    """True when the person's photo is due: never checked; or, with a photo stored
    (`has_avatar = 1`), last checked a day ago or more; or, with none stored, ten
    minutes ago or more. The same statement stamps `avatar_updated_at`, so two
    messages arriving together start one fetch, and a fetch that fails is not
    retried before the next due moment (tomorrow, or in ten minutes without a photo)."""
    moment = now or datetime.now(UTC)
    with conn:
        cursor = conn.execute(
            "UPDATE users SET avatar_updated_at = :now WHERE id = :id "
            "AND (avatar_updated_at IS NULL OR avatar_updated_at <= "
            "CASE WHEN has_avatar = 1 THEN :stored_before ELSE :missing_before END)",
            {
                "now": to_iso(moment),
                "id": user_id,
                "stored_before": to_iso(moment - REFRESH_EVERY),
                "missing_before": to_iso(moment - REFRESH_EVERY_MISSING),
            },
        )
    return cursor.rowcount == 1


def save_avatar(conn: sqlite3.Connection, settings: Settings, user_id: int, image: bytes) -> None:
    """Store the photo (replacing the old one in one rename), then set the flag."""
    settings.avatars_dir.mkdir(parents=True, exist_ok=True)
    target = avatar_path(settings, user_id)
    temporary = target.with_name(target.name + ".tmp")
    temporary.write_bytes(image)
    temporary.replace(target)
    with conn:
        conn.execute("UPDATE users SET has_avatar = 1 WHERE id = ?", (user_id,))


def pin_avatar(conn: sqlite3.Connection, settings: Settings, user_id: int, image: bytes) -> None:
    """Store a photo put by hand and pin it, so the bot's check leaves it alone."""
    save_avatar(conn, settings, user_id, image)
    pin_path(settings, user_id).touch()


def forget_avatar(conn: sqlite3.Connection, settings: Settings, user_id: int) -> None:
    """No photo for the person any more (none set, or hidden from bots): the flag
    goes first, then the app's own copy of the old photo and its pin, so initials show
    again and a photo the person took away is not kept on the volume."""
    with conn:
        conn.execute("UPDATE users SET has_avatar = 0 WHERE id = ?", (user_id,))
    avatar_path(settings, user_id).unlink(missing_ok=True)
    pin_path(settings, user_id).unlink(missing_ok=True)
