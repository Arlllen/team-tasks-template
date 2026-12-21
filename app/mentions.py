"""Mentions (TT-35): `@username` in a comment or a task's description names a teammate.

The owner, 2026-09-24 (~04:07, widened ~21:05): a handle in a comment or a description
becomes the person (a chip on the dashboard) and reaches them in Telegram, once per NEW
mention. The title is not read.

- `handles(text)`: the handles a text holds, lower case, in the order they first appear,
  each with the line it first appears on. A handle is `@` and a run of ASCII letters,
  digits and `_` (a Telegram username), and it is not a handle:
  - right after a letter, a digit, `_`, `@`, `/`, `\\` or a backtick (an email address
    `ann@example.com`, a path `medium.com/@ann`, `_@ann_`);
  - when the run goes on with a letter or a digit of any script, `@`, or `.` / `-` and
    a word character (`@ann.com`, `@ann-bot`): the end of a sentence (`@ann.`, `@ann,`)
    ends the handle;
  - inside code (a fenced block, a `code span`), a Markdown link (`[label](https://...)`)
    or a URL (`http(s)://...` up to the next space; a URL without a scheme is caught by
    its `/` or its letters before the `@`).
  The dashboard's renderer (app/static/js/markdown.js, mention.js) keeps the same edges,
  held to one table of cases (tests/fixtures/mention-edges.json).
- A handle names a user whose `username` matches it in any case. A NEW row needs a
  person a task can go to (app/users.py `ASSIGNABLE_SQL`: active, or a pending teammate
  on the allowlist); a row already stored stays while its handle stays in the text, so a
  teammate who left since keeps the chip of an old text and no edit re-sends anything.
- `sync_mentions` stores who a text names (the `mentions` table, migration 16: `kind`
  `comment` / `task`, `ref_id`, `user_id`) and answers who is new; `emit_mentions` also
  writes one `mentioned` event per new person but the writer (a person is not mentioned by
  their own text; their row is stored all the same, so a colleague's later edit of that
  text does not "mention" them either). Both run inside the caller's write transaction.
- `backfill_mentions` stores the rows of every text already there, silently: migration 16
  and the restore of an image written before it (app/backup.py).
"""

from __future__ import annotations

import re
import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from app.events import emit
from app.users import ASSIGNABLE_SQL, NAMEABLE_SQL

KINDS: tuple[str, ...] = ("comment", "task")
# The line a `mentioned` event keeps (the notification cuts it to one short line).
LINE_KEEP = 500

_FENCE = re.compile(r"\s*```")
_CODE_SPAN = re.compile(r"`[^`\n]+`")
_MD_LINK = re.compile(r"\[[^\]\n]+\]\((?:https?://|mailto:)[^)\s]*\)", re.IGNORECASE)
_URL = re.compile(r"https?://\S+", re.IGNORECASE)
_HANDLE = re.compile(r"(?<![\w@/\\`])@([A-Za-z0-9_]+)(?![\w@]|[.\-]\w)")
_IN_CHUNK = 500  # well under SQLite's bound-parameter limit


@dataclass(frozen=True)
class Handle:
    name: str  # lower case, no `@`
    line: str  # the line it first appears on, as written, stripped


@dataclass(frozen=True)
class Mentioned:
    user_id: int
    line: str


def _blank(match: re.Match[str]) -> str:
    return "\x00" * len(match.group(0))


def _masked(lines: Sequence[str]) -> list[str]:
    """The lines with code, Markdown links and URLs blanked out (same lengths)."""
    out: list[str] = []
    fenced = False
    for line in lines:
        if _FENCE.match(line):
            fenced = not fenced
            out.append("\x00" * len(line))
            continue
        if fenced:
            out.append("\x00" * len(line))
            continue
        line = _CODE_SPAN.sub(_blank, line)
        line = _MD_LINK.sub(_blank, line)
        out.append(_URL.sub(_blank, line))
    return out


def handles(text: str | None) -> list[Handle]:
    """The handles `text` holds (see the module docstring), each once, in order."""
    if not text or "@" not in text:
        return []
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    found: dict[str, Handle] = {}
    for number, line in enumerate(_masked(lines)):
        for match in _HANDLE.finditer(line):
            name = match.group(1).lower()
            if name not in found:
                found[name] = Handle(name, lines[number].strip())
    return list(found.values())


def first_line(text: str) -> str:
    """A comment's first line (a comment is stored stripped, so it is not blank)."""
    return text.replace("\r\n", "\n").replace("\r", "\n").split("\n", 1)[0].strip()


def _team_by_handle(conn: sqlite3.Connection) -> dict[str, list[tuple[int, bool]]]:
    """Every user with a username: lower-case username -> [(id, a task can go to them)]."""
    rows = conn.execute(
        f"SELECT u.id, u.username, ({ASSIGNABLE_SQL}) AS assignable FROM users u "
        "WHERE u.username IS NOT NULL ORDER BY u.id"
    ).fetchall()
    team: dict[str, list[tuple[int, bool]]] = {}
    for row in rows:
        team.setdefault(str(row["username"]).lower(), []).append(
            (int(row["id"]), bool(row["assignable"]))
        )
    return team


def _stored(conn: sqlite3.Connection, kind: str, ref_id: int) -> list[int]:
    rows = conn.execute(
        "SELECT user_id FROM mentions WHERE kind = ? AND ref_id = ? ORDER BY rowid",
        (kind, ref_id),
    ).fetchall()
    return [int(row["user_id"]) for row in rows]


def _who_see(
    conn: sqlite3.Connection, kind: str, ref_id: int, named: list[Mentioned]
) -> list[Mentioned]:
    """TT-93: on a private board's task a handle names only the people who see the board
    (its viewers and the admin); anyone else's stays plain text: no row, no message."""
    private = conn.execute(  # a DB before PRIVATE_MIGRATION (migration 16's backfill): none
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'board_viewers'"
    ).fetchone()
    if not named or private is None:
        return named
    sql = "SELECT t.board_id, b.private FROM tasks t JOIN boards b ON b.id = t.board_id " + (
        "WHERE t.id = ?" if kind == "task" else "JOIN comments c ON c.task_id = t.id WHERE c.id = ?"
    )
    row = conn.execute(sql, (ref_id,)).fetchone()
    if row is None or not row[1]:
        return named
    from app.boards import sees_board  # late: app.boards -> app.statuses -> app.events

    board_id = int(row[0])
    return [m for m in named if sees_board(conn, m.user_id, board_id)]


def sync_mentions(
    conn: sqlite3.Connection, kind: str, ref_id: int, text: str | None
) -> list[Mentioned]:
    """Store who `text` names now and answer who is NEW (the caller owns the transaction).

    Rows of people the text no longer names go; a person named again after that is new
    again. The order of the rows is the order people were first named."""
    if kind not in KINDS:
        raise ValueError(f"unknown mention kind {kind!r}")
    stored = _stored(conn, kind, ref_id)
    named: list[Mentioned] = []
    found = handles(text)
    if found:
        team = _team_by_handle(conn)
        seen: set[int] = set()
        for handle in found:
            for user_id, assignable in team.get(handle.name, ()):
                if user_id in seen or not (assignable or user_id in stored):
                    continue
                seen.add(user_id)
                named.append(Mentioned(user_id, handle.line))
    named = _who_see(conn, kind, ref_id, named)  # TT-93: a private board's people only
    keep = {mention.user_id for mention in named}
    gone = [user_id for user_id in stored if user_id not in keep]
    if gone:
        conn.executemany(
            "DELETE FROM mentions WHERE kind = ? AND ref_id = ? AND user_id = ?",
            [(kind, ref_id, user_id) for user_id in gone],
        )
    new = [mention for mention in named if mention.user_id not in stored]
    conn.executemany(
        "INSERT INTO mentions (kind, ref_id, user_id) VALUES (?, ?, ?)",
        [(kind, ref_id, mention.user_id) for mention in new],
    )
    return new


def emit_mentions(
    conn: sqlite3.Connection,
    task_id: int,
    actor_id: int,
    kind: str,
    ref_id: int,
    text: str | None,
) -> list[int]:
    """`sync_mentions`, then one `mentioned` event per newly named person but the writer;
    returns the event ids (the caller queues their deliveries). The event keeps the line
    the notification quotes: a comment's first line, or the description's line that
    holds the handle (docs/API.md, the `mentioned` event)."""
    event_ids: list[int] = []
    lead = first_line(text) if kind == "comment" and text else None
    for mention in sync_mentions(conn, kind, ref_id, text):
        if mention.user_id == actor_id:
            continue  # a person is not mentioned by their own text
        line = lead if lead is not None else mention.line
        payload = {
            "user_id": mention.user_id,
            "kind": kind,
            "ref_id": ref_id,
            "line": line[:LINE_KEEP],
        }
        event_ids.append(emit(conn, task_id, actor_id, "mentioned", payload))
    return event_ids


def backfill_mentions(conn: sqlite3.Connection) -> int:
    """The rows of every description and comment already written, no event (migration 16,
    and the restore of an image written before it). Returns how many rows it stored."""
    stored = 0
    tasks = conn.execute(
        "SELECT id, description FROM tasks WHERE description LIKE '%@%' ORDER BY id"
    ).fetchall()
    for row in tasks:
        stored += len(sync_mentions(conn, "task", int(row["id"]), row["description"]))
    comments = conn.execute("SELECT id, body FROM comments WHERE body LIKE '%@%' ORDER BY id")
    for row in comments.fetchall():
        stored += len(sync_mentions(conn, "comment", int(row["id"]), row["body"]))
    return stored


def load_mentions(
    conn: sqlite3.Connection, kind: str, ref_ids: Sequence[int]
) -> dict[int, list[dict[str, Any]]]:
    """`{ref id: [{id, name, username, has_avatar}, ...]}` in the order people were first
    named, one batched query per 500 ids. Only people an answer may name (app/users.py
    `NAMEABLE_SQL`: active, or a username on the allowlist) are listed."""
    result: dict[int, list[dict[str, Any]]] = {ref_id: [] for ref_id in ref_ids}
    ids = list(result)
    for start in range(0, len(ids), _IN_CHUNK):
        chunk = ids[start : start + _IN_CHUNK]
        marks = ", ".join("?" for _ in chunk)
        rows = conn.execute(
            "SELECT m.ref_id, u.id, u.name, u.username, u.has_avatar FROM mentions m "
            f"JOIN users u ON u.id = m.user_id WHERE m.kind = ? AND m.ref_id IN ({marks}) "
            f"AND (u.state = 'active' OR {NAMEABLE_SQL}) ORDER BY m.ref_id, m.rowid",
            [kind, *chunk],
        ).fetchall()
        for row in rows:
            result[int(row["ref_id"])].append(
                {
                    "id": row["id"],
                    "name": row["name"],
                    "username": row["username"],
                    "has_avatar": bool(row["has_avatar"]),
                }
            )
    return result


def delete_family_mentions(conn: sqlite3.Connection, task_id: int) -> None:
    """The rows of a task, its subtasks and all their comments (`delete_task`, before the
    comments go: the comment rows are found through them)."""
    conn.execute(
        "DELETE FROM mentions WHERE kind = 'comment' AND ref_id IN (SELECT c.id FROM comments c "
        "JOIN tasks t ON t.id = c.task_id WHERE t.id = ? OR t.parent_id = ?)",
        (task_id, task_id),
    )
    conn.execute(
        "DELETE FROM mentions WHERE kind = 'task' AND ref_id IN "
        "(SELECT id FROM tasks WHERE id = ? OR parent_id = ?)",
        (task_id, task_id),
    )
