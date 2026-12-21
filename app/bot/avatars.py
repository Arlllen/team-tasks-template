"""The bot's side of TT-14: a person's Telegram profile photo, once a day, and
every ten minutes while the bot has no photo of the person (TT-51).

After any private message from an active user whose photo is due
(app/avatars.py `claim_refresh`: never checked; with a photo stored, a day ago
or more; with none, ten minutes ago or more, so a person who has just let
non-contacts see their photo gets it with their first message ten minutes
after the last check, not tomorrow), the handler adds a `FetchAvatar` action;
`process_update()` performs it after the replies went out:

1. `getUserProfilePhotos(user_id, limit=1)`: the newest photo, in its sizes;
2. `getFile` on the smallest size whose shorter side is at least 160 px (the
   biggest one when none is that big);
3. the download (app/bot/client.py `download_file`) into
   `DATA_DIR/avatars/<user id>.jpg`, replacing the old one.

No photo, or Telegram refusing to show it (a 400 / 403 answer to step 1):
nothing is stored, and a photo stored before goes (the person removed or hid
it). Any other failure (network, 5xx, a file that is not a JPEG) keeps what
was there. The check is stamped before step 1 either way, so the next one is
tomorrow, or in ten minutes while no photo is stored. A photo an admin pinned
(TT-81, app/avatars.py) is never asked about, replaced or removed. Nothing here logs a URL
or a file path: the download URL carries the bot token.
"""

from __future__ import annotations

import asyncio
import logging
import sqlite3
from typing import Any

from app.avatars import claim_refresh, forget_avatar, is_pinned, save_avatar
from app.bot.actions import FetchAvatar
from app.bot.client import BotApi, TelegramError
from app.config import Settings
from app.db import connect
from app.users import get_user_by_telegram_id

log = logging.getLogger(__name__)

MIN_SIDE = 160  # px: the smallest size that is still sharp in a 24 px disc on any screen
MAX_BYTES = 1024 * 1024  # a 160-640 px profile photo is tens of KB
FETCH_DEADLINE = 20.0  # seconds for all three steps: the webhook waits for them
REFUSED = frozenset({400, 403})  # Telegram will not show this person's photo to the bot
JPEG_MAGIC = b"\xff\xd8\xff"

STORED = "stored"
NO_PHOTO = "none"
FAILED = "failed"
PINNED = "pinned"


def fetch_if_due(conn: sqlite3.Connection, telegram_id: int) -> FetchAvatar | None:
    """The fetch for an active user whose photo is due (and stamp the check), else None."""
    user = get_user_by_telegram_id(conn, telegram_id)
    if user is None or not user.is_active or not claim_refresh(conn, user.id):
        return None
    return FetchAvatar(user.id, telegram_id)


def _side(size: dict[str, Any]) -> int:
    return min(int(size["width"]), int(size["height"]))


def _is_size(value: object) -> bool:
    if not isinstance(value, dict):
        return False
    file_id, width, height = value.get("file_id"), value.get("width"), value.get("height")
    return (
        isinstance(file_id, str)
        and bool(file_id)
        and all(isinstance(n, int) and not isinstance(n, bool) and n > 0 for n in (width, height))
    )


def pick_size(photos: object) -> str | None:
    """The `file_id` to fetch from a `UserProfilePhotos`: of the newest photo, the
    smallest size with both sides at least `MIN_SIDE`, else the biggest; None when
    there is no photo."""
    if not isinstance(photos, dict):
        return None
    rows = photos.get("photos")
    if not isinstance(rows, list) or not rows or not isinstance(rows[0], list):
        return None
    sizes: list[dict[str, Any]] = [size for size in rows[0] if _is_size(size)]
    if not sizes:
        return None
    sharp = [size for size in sizes if _side(size) >= MIN_SIDE]
    chosen = min(sharp, key=_side) if sharp else max(sizes, key=_side)
    file_id: str = chosen["file_id"]
    return file_id


def _store(settings: Settings, user_id: int, image: bytes) -> None:
    conn = connect(settings.db_path)
    try:
        save_avatar(conn, settings, user_id, image)
    finally:
        conn.close()


def _forget(settings: Settings, user_id: int) -> None:
    conn = connect(settings.db_path)
    try:
        forget_avatar(conn, settings, user_id)
    finally:
        conn.close()


async def _fetch(api: BotApi, settings: Settings, action: FetchAvatar) -> str:
    who = action.user_id
    if is_pinned(settings, who):
        return PINNED
    photos: dict[str, Any] | None
    try:
        photos = await api.get_user_profile_photos(action.telegram_id, limit=1)
    except TelegramError as exc:
        if exc.status not in REFUSED:
            log.warning("avatar of user #%d: %s; next try when due", who, exc)
            return FAILED
        log.info("avatar of user #%d: Telegram does not show it (%s)", who, exc.status)
        photos = None
    file_id = pick_size(photos)
    if file_id is None:
        await asyncio.to_thread(_forget, settings, who)
        log.info("avatar of user #%d: no photo the bot may see; initials", who)
        return NO_PHOTO
    try:
        found = await api.get_file(file_id)
        file_path = found.get("file_path")
        if not isinstance(file_path, str) or not file_path:
            raise TelegramError("getFile", None, "no file path in the answer")
        image = await api.download_file(file_path, MAX_BYTES)
    except TelegramError as exc:
        log.warning("avatar of user #%d: %s; next try when due", who, exc)
        return FAILED
    if not image.startswith(JPEG_MAGIC):
        log.warning("avatar of user #%d: the file is not a JPEG; not stored", who)
        return FAILED
    await asyncio.to_thread(_store, settings, who, image)
    log.info("avatar of user #%d stored (%d bytes)", who, len(image))
    return STORED


async def fetch_avatar(api: BotApi, settings: Settings, action: FetchAvatar) -> str:
    """Perform one `FetchAvatar`: "stored", "none", "failed" or "pinned". Never raises."""
    try:
        return await asyncio.wait_for(_fetch(api, settings, action), FETCH_DEADLINE)
    except TimeoutError:
        log.warning(
            "avatar of user #%d: no answer within %d s; next try when due",
            action.user_id,
            FETCH_DEADLINE,
        )
    except Exception as exc:
        # The type only: an exception message may quote a URL with the token.
        log.error("avatar of user #%d: %s", action.user_id, type(exc).__name__)
    return FAILED
