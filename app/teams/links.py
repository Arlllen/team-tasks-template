"""A person's Teams chat (`teams_links`, migration 21): read, write, block.

One row per person who connected Teams: the conversation reference Teams gave on the
first activity of their chat with our bot (the Entra object id, the conversation id,
the `serviceUrl`, the tenant) and `blocked_at`, stamped when Teams answered a send with
403 `MessageWritesBlocked` (the person blocked or uninstalled the bot; the Telegram
twin is `users.bot_blocked_at`). Part 2's Connect flow writes the rows (`save_link`);
in part 1 only the tests and the smoke's helper do. In the backup image.

"Reachable" (the outbox's rule of rows): Teams is on in this process
(`app.teams.teams_available`), the person has a row, and it is not blocked.
"""

from __future__ import annotations

import sqlite3

from app.db import now_iso
from app.teams import teams_available
from app.teams.transport import TeamsLink


def get_link(conn: sqlite3.Connection, user_id: int) -> TeamsLink | None:
    row = conn.execute("SELECT * FROM teams_links WHERE user_id = ?", (user_id,)).fetchone()
    if row is None:
        return None
    return TeamsLink(
        user_id=int(row["user_id"]),
        aad_object_id=str(row["aad_object_id"]),
        conversation_id=str(row["conversation_id"]),
        service_url=str(row["service_url"]),
        tenant_id=str(row["tenant_id"]),
        linked_at=str(row["linked_at"]),
        blocked_at=row["blocked_at"],
    )


def is_linked(conn: sqlite3.Connection, user_id: int) -> bool:
    """The person has a Teams chat that is not blocked (whether Teams is on or not)."""
    row = conn.execute(
        "SELECT 1 FROM teams_links WHERE user_id = ? AND blocked_at IS NULL", (user_id,)
    ).fetchone()
    return row is not None


def teams_reachable(conn: sqlite3.Connection, user_id: int) -> bool:
    """A card can go to this person now: Teams is on here, they are linked, not blocked.
    No query at all while Teams is off."""
    return teams_available() and is_linked(conn, user_id)


def save_link(
    conn: sqlite3.Connection,
    user_id: int,
    *,
    aad_object_id: str,
    conversation_id: str,
    service_url: str,
    tenant_id: str,
    now: str | None = None,
) -> TeamsLink:
    """Link (or re-link) a person's Teams chat; a re-link clears the block. One Teams
    account belongs to one person: an older row of another person with the same Entra
    object id goes (their notifications fall back to Telegram)."""
    stamp = now or now_iso()
    with conn:
        conn.execute(
            "DELETE FROM teams_links WHERE aad_object_id = ? AND user_id <> ?",
            (aad_object_id, user_id),
        )
        conn.execute(
            "INSERT INTO teams_links (user_id, aad_object_id, conversation_id, service_url, "
            "tenant_id, linked_at, blocked_at) VALUES (?, ?, ?, ?, ?, ?, NULL) "
            "ON CONFLICT (user_id) DO UPDATE SET aad_object_id = excluded.aad_object_id, "
            "conversation_id = excluded.conversation_id, service_url = excluded.service_url, "
            "tenant_id = excluded.tenant_id, linked_at = excluded.linked_at, blocked_at = NULL",
            (user_id, aad_object_id, conversation_id, service_url, tenant_id, stamp),
        )
    link = get_link(conn, user_id)
    assert link is not None
    return link


def mark_blocked(conn: sqlite3.Connection, user_id: int, stamp: str) -> None:
    """Teams refused the person's chat (403 `MessageWritesBlocked`): stamp it once. The
    caller owns the transaction (the outbox's failure record)."""
    conn.execute(
        "UPDATE teams_links SET blocked_at = ? WHERE user_id = ? AND blocked_at IS NULL",
        (stamp, user_id),
    )
