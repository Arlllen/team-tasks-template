"""Idempotent creates (TT-42, external review A2): the `Idempotency-Key` store.

A create that carries a key stores its answer (status + body) under
(the acting person, the key) in the SAME transaction as the rows it wrote, so
the stored answer is exactly what is on disk. A repeat of the key with the
same request gets that answer again and creates nothing; the same key with
another request (another body, or another endpoint) is 422
`idempotency_mismatch`. Keys are per person: another person's key of the same
spelling is a different key. A key is kept 24 hours; the lookup forgets older
ones (and deletes them) before it looks.

Only successful creates are stored: a refused request (400, 404) wrote nothing,
so a retry is simply validated again.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from app.db import to_iso
from app.errors import ApiError

KEY_TTL = timedelta(hours=24)


@dataclass(frozen=True)
class StoredAnswer:
    status: int
    body: dict[str, Any]


def fingerprint(operation: str, body: Mapping[str, Any]) -> str:
    """A hash of the request: the operation (method and path) and the JSON body,
    key order ignored."""
    canonical = json.dumps(
        {"operation": operation, "body": body},
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def lookup(
    conn: sqlite3.Connection,
    user_id: int,
    key: str,
    request_hash: str,
    now: datetime | None = None,
) -> StoredAnswer | None:
    """The stored answer of this person's key, or None. Call inside the write's
    `BEGIN IMMEDIATE`: two requests with one key then serialize, and the second
    finds the first one's answer."""
    moment = now or datetime.now(UTC)
    conn.execute("DELETE FROM idempotency_keys WHERE created_at < ?", (to_iso(moment - KEY_TTL),))
    row = conn.execute(
        "SELECT request_hash, status, body FROM idempotency_keys "
        "WHERE user_id = ? AND idem_key = ?",
        (user_id, key),
    ).fetchone()
    if row is None:
        return None
    if row["request_hash"] != request_hash:
        raise ApiError(
            422,
            "idempotency_mismatch",
            "this Idempotency-Key was used for a different request in the last 24 hours; "
            "use a new key for a new operation and the same key only to retry the same one",
        )
    body = json.loads(row["body"])
    return StoredAnswer(int(row["status"]), body if isinstance(body, dict) else {})


def remember(
    conn: sqlite3.Connection,
    user_id: int,
    key: str,
    request_hash: str,
    status: int,
    body: Mapping[str, Any],
    now: datetime | None = None,
) -> None:
    """Store the answer in the caller's transaction (it commits with the write)."""
    moment = now or datetime.now(UTC)
    conn.execute(
        "INSERT INTO idempotency_keys (user_id, idem_key, request_hash, status, body, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (
            user_id,
            key,
            request_hash,
            status,
            json.dumps(body, ensure_ascii=False),
            to_iso(moment),
        ),
    )
