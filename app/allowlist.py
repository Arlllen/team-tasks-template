"""The allowlist: who may get in without an admin's approval.

An entry is a phone (E.164, `+380501234567`) or a Telegram username (stored
lower-case without `@`). Seeded from `ALLOWED_PHONES` / `ALLOWED_USERNAMES`,
extended by the bot's admin commands and `scripts/admin.py`.
"""

from __future__ import annotations

import sqlite3

from app.config import normalize_phone, normalize_username
from app.db import now_iso

KINDS: tuple[str, ...] = ("phone", "username")


def parse_entry(raw: str) -> tuple[str, str] | None:
    """What an admin typed in a bot command: `+380...` / `00380...` -> ("phone",
    E.164); `@name` -> ("username", name); anything else -> None.

    The `@` is required: a bare word is too easily a person's first name
    (`/approve Ivan`), and allowlisting it would let in whoever holds that
    Telegram username. A bare number is a Telegram id, so phones need `+`/`00`.
    The env lists (ALLOWED_USERNAMES, ADMIN_USERNAMES) stay lenient.
    """
    text = raw.strip()
    if text.startswith(("+", "00")):
        phone = normalize_phone(text)
        return ("phone", phone) if phone else None
    if text.startswith("@"):
        name = normalize_username(text)
        return ("username", name) if name else None
    return None


def display(kind: str, value: str) -> str:
    return f"@{value}" if kind == "username" else value


def add_entry(
    conn: sqlite3.Connection,
    kind: str,
    value: str,
    *,
    note: str | None = None,
    added_by: int | None = None,
) -> bool:
    """Add an entry (idempotent). True if it was new."""
    if kind not in KINDS:
        raise ValueError(f"unknown allowlist kind {kind!r}")
    with conn:
        cur = conn.execute(
            "INSERT OR IGNORE INTO allowlist (kind, value, note, added_by, created_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (kind, value, note, added_by, now_iso()),
        )
    return cur.rowcount == 1


def is_allowed(
    conn: sqlite3.Connection, *, phone: str | None = None, username: str | None = None
) -> bool:
    """True when the phone or the (case-insensitive) username is on the allowlist."""
    checks: list[tuple[str, str]] = []
    if phone:
        checks.append(("phone", phone))
    if username:
        name = normalize_username(username)
        if name:
            checks.append(("username", name))
    for kind, value in checks:
        row = conn.execute(
            "SELECT 1 FROM allowlist WHERE kind = ? AND value = ?", (kind, value)
        ).fetchone()
        if row:
            return True
    return False
