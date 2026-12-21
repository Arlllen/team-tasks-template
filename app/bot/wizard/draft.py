"""The /new draft: one row per person in `bot_wizard` (TT-12), and reading its answers."""

from __future__ import annotations

import json
import logging
import secrets
import sqlite3
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from app.db import now_iso, to_iso

log = logging.getLogger(__name__)


DRAFT_TTL = timedelta(hours=24)

STEPS: tuple[str, ...] = (
    "board",
    "title",
    "description",
    "assignees",
    "deadline",
    "past",
    "confirm",
)


# --- the draft ---------------------------------------------------------------------


@dataclass
class Draft:
    user_id: int
    draft_id: str  # a fresh random id per draft; every button of the draft carries it
    step: str
    data: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class DraftPhoto:
    """TT-20c: the photo the description step took (`photo` in the draft's answers),
    stored on the task as its file at Create: Telegram's file id, the declared size,
    the message it came in (the save's Idempotency-Key) and the name it gets."""

    file_id: str
    file_size: int | None
    message_id: int
    name: str | None

    def stored(self) -> dict[str, Any]:
        return asdict(self)


def new_draft(user_id: int) -> Draft:
    return Draft(user_id, secrets.token_hex(4), "board")


def wizard_key(draft_id: str) -> str:
    """The Idempotency-Key of a draft's create (TT-42): one per draft, per person."""
    return f"bot-wizard-{draft_id}"


def load_draft(conn: sqlite3.Connection, user_id: int) -> tuple[Draft | None, bool]:
    """(the user's live draft or None, whether a stale one was dropped just now).

    Every call also clears everyone's drafts older than DRAFT_TTL, and a live
    draft's clock restarts: any interaction with it (an answer, a button, a
    nudge, Continue) keeps an active draft from expiring half-way.
    """
    cutoff = to_iso(datetime.now(UTC) - DRAFT_TTL)
    row = conn.execute(
        "SELECT draft_id, step, data, updated_at FROM bot_wizard WHERE user_id = ?", (user_id,)
    ).fetchone()
    with conn:
        conn.execute("DELETE FROM bot_wizard WHERE updated_at < ?", (cutoff,))
    if row is None:
        return None, False
    if str(row["updated_at"]) < cutoff:
        return None, True
    try:
        data = json.loads(row["data"])
    except (TypeError, json.JSONDecodeError):
        data = None
    if not isinstance(data, dict) or row["step"] not in STEPS or not row["draft_id"]:
        log.warning("user #%d: an unreadable wizard draft was dropped", user_id)
        delete_draft(conn, user_id)
        return None, False
    with conn:
        conn.execute("UPDATE bot_wizard SET updated_at = ? WHERE user_id = ?", (now_iso(), user_id))
    return Draft(user_id, str(row["draft_id"]), str(row["step"]), data), False


def save_draft(conn: sqlite3.Connection, draft: Draft) -> None:
    with conn:
        conn.execute(
            "INSERT INTO bot_wizard (user_id, draft_id, step, data, updated_at) "
            "VALUES (?, ?, ?, ?, ?) ON CONFLICT (user_id) DO UPDATE SET "
            "draft_id = excluded.draft_id, step = excluded.step, data = excluded.data, "
            "updated_at = excluded.updated_at",
            (
                draft.user_id,
                draft.draft_id,
                draft.step,
                json.dumps(draft.data, ensure_ascii=False),
                now_iso(),
            ),
        )


def delete_draft(
    conn: sqlite3.Connection,
    user_id: int,
    *,
    draft_id: str | None = None,
    step: str | None = None,
) -> bool:
    """True when a draft (this one / at this step, if given) was there and is gone now."""
    sql = "DELETE FROM bot_wizard WHERE user_id = ?"
    params: list[Any] = [user_id]
    if draft_id is not None:
        sql += " AND draft_id = ?"
        params.append(draft_id)
    if step is not None:
        sql += " AND step = ?"
        params.append(step)
    with conn:
        return conn.execute(sql, params).rowcount > 0


# --- reading the draft -----------------------------------------------------------------


def _text(data: dict[str, Any], key: str) -> str | None:
    value = data.get(key)
    return value if isinstance(value, str) and value else None


def _selected(data: dict[str, Any]) -> list[int]:
    raw = data.get("assignee_ids")
    if not isinstance(raw, list):
        return []
    return [item for item in raw if isinstance(item, int) and not isinstance(item, bool)]


def _whole(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def draft_photo(data: dict[str, Any]) -> DraftPhoto | None:
    """The draft's photo (TT-20c), or None when it has none (or it does not read)."""
    raw = data.get("photo")
    if not isinstance(raw, dict):
        return None
    file_id, message_id, name = raw.get("file_id"), _whole(raw.get("message_id")), raw.get("name")
    if not isinstance(file_id, str) or not file_id or message_id is None:
        return None
    return DraftPhoto(
        file_id, _whole(raw.get("file_size")), message_id, name if isinstance(name, str) else None
    )
