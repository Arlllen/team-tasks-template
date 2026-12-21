"""Comments on a task and the event log view of a task.

TT-20a: a comment may carry files (app/attachments.py): every Comment has its
`attachments`, and `add_comment` with `files` stores them in the comment's own
transaction (the text is optional then).
"""

from __future__ import annotations

import json
import sqlite3
from typing import TYPE_CHECKING, Any

from app import idempotency
from app.attachments import (
    forget,
    load_comment_files,
    make_room,
    request_hash,
    store_files,
)
from app.boards import Seen
from app.db import now_iso
from app.errors import bad_request, not_found
from app.events import emit, queue_deliveries
from app.links import sync_links
from app.mentions import emit_mentions, load_mentions
from app.users import User
from app.writes import Dispatcher, WriteResult, check_fields, parse_idempotency_key

if TYPE_CHECKING:
    from app.attachments import Evicted, FilesToStore

BODY_MAX = 4000
EXCERPT_MAX = 100
COMMENT_FIELDS: tuple[str, ...] = ("body",)

COMMENT_SELECT = """
SELECT c.*, u.name AS author_name, u.username AS author_username
FROM comments c JOIN users u ON u.id = c.author_id
"""


def serialize_comment(
    row: sqlite3.Row, mentions: list[dict[str, Any]], attachments: list[dict[str, Any]]
) -> dict[str, Any]:
    """A `COMMENT_SELECT` row as the contract `Comment`; `mentions` (TT-35): the people
    its `@username` handles name (app/mentions.py `load_mentions`); `attachments`
    (TT-20a): its files, always present (app/attachments.py `load_comment_files`)."""
    return {
        "id": row["id"],
        "task_id": row["task_id"],
        "author": {
            "id": row["author_id"],
            "name": row["author_name"],
            "username": row["author_username"],
        },
        "body": row["body"],
        "created_at": row["created_at"],
        "mentions": mentions,
        "attachments": attachments,
    }


def _serialize_rows(conn: sqlite3.Connection, rows: list[sqlite3.Row]) -> list[dict[str, Any]]:
    ids = [int(row["id"]) for row in rows]
    mentions = load_mentions(conn, "comment", ids)
    files = load_comment_files(conn, ids)
    return [serialize_comment(row, mentions[int(row["id"])], files[int(row["id"])]) for row in rows]


def list_comments(conn: sqlite3.Connection, task_id: int) -> list[dict[str, Any]]:
    rows = conn.execute(
        COMMENT_SELECT + " WHERE c.task_id = ? ORDER BY c.id", (task_id,)
    ).fetchall()
    return _serialize_rows(conn, rows)


def get_comment(conn: sqlite3.Connection, comment_id: int) -> dict[str, Any]:
    row = conn.execute(COMMENT_SELECT + " WHERE c.id = ?", (comment_id,)).fetchone()
    assert row is not None
    return _serialize_rows(conn, [row])[0]


def parse_body(value: object, *, optional: bool = False) -> str:
    """The comment's text, trimmed; `optional` (a comment with files, TT-20a): absent or
    blank is `''`."""
    if optional and (value is None or (isinstance(value, str) and not value.strip())):
        return ""
    if not isinstance(value, str) or not value.strip():
        raise bad_request("body_required", "body is required")
    body = value.strip()
    if len(body) > BODY_MAX:
        raise bad_request("body_too_long", f"body is longer than {BODY_MAX} characters")
    return body


def add_comment(
    conn: sqlite3.Connection,
    actor: User,
    task_id: int,
    payload: dict[str, Any],
    *,
    idempotency_key: str | None = None,
    dispatcher: Dispatcher | None = None,
    files: FilesToStore | None = None,
    seen: Seen,
) -> WriteResult:
    """Insert a comment (the task must exist on a board in `seen`, TT-93: 404) and emit
    `comment_added`; answer 201.

    TT-35: the people its `@username` handles name are stored (app/mentions.py) and
    each gets a `mentioned` event (the author excepted); they hear of the comment
    through it alone, `comment_added` leaves them out (app/events.py). TT-21: its links
    and file names go into the link index (app/links.py) as the author's, at its time.

    TT-42: a key other than `body` is 400 `unknown_field`; with an
    `idempotency_key` a repeat of the same request answers the stored 201 and
    adds nothing (another request under the key: 422); the comment, its
    event's outbox rows and the key commit together, then `dispatcher` (if
    any) delivers the notifications. The task is looked up first, replay or
    not: once it is deleted every request to it is 404, a replay included
    (never a 201 for a comment that went with its task).

    TT-20a: `files` (a multipart comment, app/attachments.py `add_comment_with_files`)
    are stored with the comment, in the same transaction, after the room is made in the
    team's file space; the text is optional then (a comment of files alone stores `''`),
    the key's fingerprint covers `{body, files: [[name, size, sha256]]}`, and the one
    `comment_added` carries the files' names (`files`). Comments never dedupe.
    """
    check_fields(payload, COMMENT_FIELDS)
    key = parse_idempotency_key(idempotency_key)
    operation = f"POST /api/tasks/{task_id}/comments"
    fingerprint = ""
    if key and files is not None:
        text = payload.get("body")
        fingerprint = request_hash(operation, text if isinstance(text, str) else None, files.files)
    elif key:
        fingerprint = idempotency.fingerprint(operation, payload)
    with_files = files is not None and len(files.files) > 0
    evicted: list[Evicted] = []
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        found = conn.execute("SELECT board_id FROM tasks WHERE id = ?", (task_id,)).fetchone()
        if found is None or int(found[0]) not in seen:
            raise not_found(f"task #{task_id}")
        if key is not None:
            stored = idempotency.lookup(conn, actor.id, key, fingerprint)
            if stored is not None:
                return WriteResult(stored.body, stored.status, (), replayed=True)
        body = parse_body(payload.get("body"), optional=with_files)
        excerpt = " ".join(body.split())
        if len(excerpt) > EXCERPT_MAX:
            excerpt = excerpt[: EXCERPT_MAX - 3].rstrip() + "..."
        created_at = now_iso()
        if files is not None and with_files:
            evicted = make_room(conn, files.settings, sum(item.size for item in files.files))
        cur = conn.execute(
            "INSERT INTO comments (task_id, author_id, body, created_at) VALUES (?, ?, ?, ?)",
            (task_id, actor.id, body, created_at),
        )
        comment_id = cur.lastrowid
        assert comment_id is not None
        event_payload: dict[str, Any] = {"comment_id": comment_id, "excerpt": excerpt}
        if files is not None and with_files:
            store_files(conn, files.settings, actor, task_id, comment_id, files.files, created_at)
            event_payload["files"] = [item.filename for item in files.files]
        event_ids = [emit(conn, task_id, actor.id, "comment_added", event_payload)]
        event_ids += emit_mentions(conn, task_id, actor.id, "comment", comment_id, body)
        sync_links(conn, task_id, comment_id, body, actor.id, created_at)  # TT-21
        queue_deliveries(conn, event_ids)
        answer = get_comment(conn, comment_id)
        if key is not None:
            idempotency.remember(conn, actor.id, key, fingerprint, 201, answer)
    if files is not None:
        forget(files.settings, evicted)
    if dispatcher is not None:
        dispatcher.dispatch(event_ids)
    return WriteResult(answer, 201, tuple(event_ids))


def serialize_event(row: sqlite3.Row) -> dict[str, Any]:
    try:
        payload = json.loads(row["payload"] or "{}")
    except json.JSONDecodeError:
        payload = {}
    actor = None
    if row["actor_id"] is not None:
        actor = {"id": row["actor_id"], "name": row["actor_name"]}
    return {
        "id": row["id"],
        "task_id": row["task_id"],
        "actor": actor,
        "type": row["type"],
        "payload": payload,
        "created_at": row["created_at"],
    }


def list_events(conn: sqlite3.Connection, task_id: int) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT e.*, u.name AS actor_name FROM events e "
        "LEFT JOIN users u ON u.id = e.actor_id WHERE e.task_id = ? ORDER BY e.id",
        (task_id,),
    ).fetchall()
    return [serialize_event(row) for row in rows]
