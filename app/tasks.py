"""Task rules: validation, queries, create/update with events, delete, serialization.

Validation raises `ApiError` with the contract codes (docs/API.md). `Done` is
the normal way to finish a task; `delete_task` removes one for good (owner
decision 2026-09-23), with its comments, events and assignees.

A task has one creator and a LIST of assignees (table `task_assignees`,
ordered by when each person was added). Clients send `assignee_ids`; the list
sent replaces the current one, `[]` or `null` clears it.

Subtasks (TT-15, docs/API.md "Subtasks"): a task may have a top-level parent
on its own board (`tasks.parent_id`, one level). A Task object carries
`parent_id`, `subtasks_total` and `subtasks_done`; a subtask also carries
`parent_title`. A PATCH's `parent_id` moves a task between the levels of its
board (the team, 2026-12-22): a top-level task without subtasks becomes a subtask
of a top-level task, a subtask goes to another parent, `null` makes it top-level
(`check_new_parent`); it lands at the bottom of its new level.

Manual order (TT-26, docs/API.md "Order"): a Task carries its `position`
inside its level (the board's top-level tasks, or one parent's subtasks);
lists follow it, a new task lands at the bottom, `after` in a PATCH moves
one task (app/ordering.py).

Mentions (TT-35, docs/API.md "Mentions"): the description's `@username` handles
name teammates (app/mentions.py); a Task carries them as `mentions`, and a create
or a description change emits one `mentioned` event per person newly named.

Links (TT-21, docs/API.md "Search"): the same two writes keep the description's rows
of the link index in step (app/links.py), with the writer and the time; `delete_task`
deletes the family's rows.

Files (TT-20a, docs/API.md "Files"): a Task carries `attachments_count`, every live
file of the task, its comments' included (app/attachments.py); `delete_task` puts the
family's files in the trash (their bytes stay 30 days) and its confirms count them.

Statuses (TT-38a, app/statuses.py): a task stores its status by name, one of the
`statuses` table's; "Done" in every list rule below means CLOSED, a status that closes
the task (`Done` and the team's closing ones, `closed_sql`). `closed_at` is set exactly
while the status closes; a new task starts `Not Started` (`DEFAULT_STATUS`), fixed.

Dependencies (TT-77, table `task_links`): `blocked_by` is the list of tasks to finish
first, any board, either level, at most 10, never the task itself nor a loop; the list
sent replaces the current one. A Task carries `blocked_by` (ids) and `blocked` (one of
them is open); a change is an `updated` event that tells nobody. Nothing changes by
itself: a finished blocker stays listed and stops blocking.
"""

from __future__ import annotations

import logging
import re
import sqlite3
from collections.abc import Collection, Sequence
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from app import idempotency
from app.boards import Seen, check_assignees_see, seen_sql
from app.config import REPEATING_STATUS
from app.db import is_row_id, now_iso
from app.errors import ApiError, bad_request, not_found
from app.events import emit, queue_deliveries, task_assignee_ids
from app.links import delete_family_links, repeat_links, sync_links
from app.mentions import delete_family_mentions, emit_mentions, load_mentions
from app.ordering import POSITION_GAP, check_after, move_after, parse_after
from app.statuses import (
    DEFAULT_STATUS,
    REPEATING_ON_SUBTASK,
    closed_sql,
    open_sql,
    parse_status,
    status_closes,
)
from app.users import (
    User,
    get_user,
    is_assignable,
    is_nameable,
    not_in_team,
    unassignable_reason,
)
from app.writes import (
    Dispatcher,
    WriteResult,
    check_fields,
    expected_revision,
    parse_idempotency_key,
)

log = logging.getLogger(__name__)

TITLE_MAX = 200

# The keys a create and a PATCH take (TT-42: any other key is 400 `unknown_field`).
CREATE_FIELDS: tuple[str, ...] = (
    "board",
    "title",
    "description",
    "status",
    "assignee_ids",
    "deadline",
    "label",
    "parent_id",
    "blocked_by",  # TT-77
)
PATCH_FIELDS: tuple[str, ...] = (
    "title",
    "description",
    "status",
    "assignee_ids",
    "deadline",
    "label",
    "parent_id",  # a move between the levels of the task's board
    "blocked_by",  # TT-77
    "after",
    "revision",
)
# Keys of a Task object (or of the old API) a client may echo back: the refusal
# says what to send instead.
TASK_FIELD_HINTS: dict[str, str] = {
    "assignees": 'send "assignee_ids", a list of user ids',
    "assignee_id": 'send "assignee_ids", a list of user ids (a task has several assignees)',
    "position": 'the order is read-only here; move a task with "after" or PUT .../order',
    "headline": "the field was dropped; put that line into the description",
    "board": "a task's board is set at creation and never changes",
    "id": "read-only: the server gives it, a PATCH names the task in the path",
    "revision": "a new task has no revision yet; send it with a PATCH",
    "creator": "the creator is whoever created the task",
    "created_at": "read-only",
    "updated_at": "read-only",
    "closed_at": "read-only; set a status that closes the task (Done)",
    "comments_count": "read-only",
    "attachments_count": "read-only",
    "links_count": "read-only",
    "attachments": "read-only: send files with POST /api/tasks/{id}/attachments",
    "subtasks_total": "read-only",
    "subtasks_done": "read-only",
    "parent_title": "read-only",
    "mentions": "read-only: write @username in the description",
    "idempotency_key": "send it as the Idempotency-Key header",
    "blocked": "read-only: it follows blocked_by (one of those tasks still open)",
    "blocks": "read-only: set blocked_by on the task that waits",
}
BLOCKED_BY_MAX = 10  # TT-77: the tasks one task may wait for
LOOP_ENDS = 3  # the ids a loop's message names at each end of a long chain
# The previous description an `updated` event keeps (TT-42): 20 KB of UTF-8 at
# most, the end of the text, the first line saying what was cut.
PREVIOUS_TEXT_MAX_BYTES = 20 * 1024
TRUNCATED_MARKER = "[the first {cut} characters are not kept]"
_MARKER_ROOM = 80


def blocked_sql(alias: str) -> str:
    """A parameter-free SQL condition (TT-77): the task `alias` waits for an open task (a
    row of `task_links` whose blocker does not close)."""
    return (
        "EXISTS (SELECT 1 FROM task_links tl JOIN tasks bt ON bt.id = tl.blocked_by_id "
        f"WHERE tl.task_id = {alias}.id AND {open_sql('bt')} AND {link_shown('bt', alias)})"
    )


def link_shown(other: str, alias: str) -> str:
    """TT-93: a link between two tasks shows on `alias` (its blocked_by, its blocks, its
    `blocked`) only when `other` is on a public board or on `alias`'s own board, so a
    task never names a private board's task to a reader of another board."""
    return (
        f"({other}.board_id = {alias}.board_id OR "
        f"{other}.board_id IN (SELECT id FROM boards WHERE private = 0))"
    )


# One statement per list: the comment and subtask counts are correlated
# subqueries (the subtask ones ride `idx_tasks_parent`) and the parent's title
# comes from a join, so a list of any length costs the same number of queries.
# `subtasks_done` (TT-38a) counts the closed subtasks: a cancelled piece is finished
# business, so a parent can reach 5/5. `links_count` (TT-77): the link index's URLs of
# the task, its description's and its comments' (kind `link`; file names are not links).
# `blocked` (TT-77): one of the tasks it waits for is open.
TASK_COLUMNS = f"""t.*, b.slug AS board_slug,
       c.id AS creator_ref_id, c.name AS creator_name, c.username AS creator_username,
       c.has_avatar AS creator_has_avatar,
       p.title AS parent_title,
       (SELECT COUNT(*) FROM comments cm WHERE cm.task_id = t.id) AS comments_count,
       (SELECT COUNT(*) FROM attachments a
        WHERE a.task_id = t.id AND a.deleted_at IS NULL) AS attachments_count,
       (SELECT COUNT(*) FROM links lk
        WHERE lk.task_id = t.id AND lk.kind = 'link') AS links_count,
       (SELECT COUNT(*) FROM tasks s WHERE s.parent_id = t.id) AS subtasks_total,
       (SELECT COUNT(*) FROM tasks s
        WHERE s.parent_id = t.id AND {closed_sql("s")}) AS subtasks_done,
       {blocked_sql("t")} AS blocked"""
TASK_FROM = """FROM tasks t
JOIN boards b ON b.id = t.board_id
JOIN users c ON c.id = t.creator_id
LEFT JOIN tasks p ON p.id = t.parent_id"""
TASK_SELECT = f"""
SELECT {TASK_COLUMNS}
{TASK_FROM}
"""

# Deadline first: the bot's `/tasks` (app/bot/handlers/tasks.py) shows the 20 most
# urgent open tasks with it. The API lists follow the manual order below.
TASK_ORDER = "ORDER BY t.deadline IS NULL, t.deadline ASC, t.id ASC"

# The API lists (TT-26): boards in their own order (`GET /api/boards`), then
# each board's manual order. In a list that mixes both levels a subtask sits
# under its parent's place: the family is ordered by the top-level task's
# (position, id), the parent comes first, then its subtasks by (position, id).
LIST_ORDER = (
    "ORDER BY b.position, b.id, coalesce(p.position, t.position), coalesce(t.parent_id, t.id), "
    "t.parent_id IS NOT NULL, t.position, t.id"
)
# The Done tab (`only_done`): the most recently finished first.
DONE_ORDER = "ORDER BY t.closed_at DESC, t.id DESC"
SUBTASK_ORDER = "ORDER BY t.position, t.id"


def _is_assignee(alias: str) -> str:
    """The user is among the assignees of the task `alias` (one `?`)."""
    return (
        f"EXISTS (SELECT 1 FROM task_assignees ta WHERE ta.task_id = {alias}.id AND ta.user_id = ?)"
    )


# "the user is among the task's assignees", for a WHERE clause with one `?`.
IS_ASSIGNEE_SQL = _is_assignee("t")


def own_part(alias: str, user: str) -> str:
    """TT-77, the owner's rule (2026-09-26 07:26, "my part is my pieces"): the task `alias`
    is not a top-level task with an OPEN piece of `user` (an SQL expression, no `?`). Such a
    parent is the frame of the person's piece, not their own task, until their pieces
    close."""
    return (
        f"NOT ({alias}.parent_id IS NULL AND EXISTS (SELECT 1 FROM tasks ow "
        "JOIN task_assignees owa ON owa.task_id = ow.id "
        f"WHERE ow.parent_id = {alias}.id AND owa.user_id = {user} AND {open_sql('ow')}))"
    )


def _owns(alias: str) -> str:
    """The user holds the task `alias` as their own (one `?`, TT-77): among its assignees,
    and not a parent with an open piece of theirs (`own_part`). Every person filter uses it
    (`assignee`, `involved`, `mine`), and so do the load and the bot's `/tasks`."""
    return (
        f"EXISTS (SELECT 1 FROM task_assignees ta WHERE ta.task_id = {alias}.id "
        f"AND ta.user_id = ? AND {own_part(alias, 'ta.user_id')})"
    )


# "the task is the user's own", for a WHERE clause with one `?`.
OWNS_SQL = _owns("t")

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_IN_CHUNK = 500  # well under SQLite's bound-parameter limit


# --- serialization ---------------------------------------------------------


def load_assignees(
    conn: sqlite3.Connection, task_ids: Sequence[int]
) -> dict[int, list[dict[str, Any]]]:
    """`{task id: [{id, name, username, has_avatar}, ...]}` in the order people were added."""
    result: dict[int, list[dict[str, Any]]] = {task_id: [] for task_id in task_ids}
    ids = list(result)
    for start in range(0, len(ids), _IN_CHUNK):
        chunk = ids[start : start + _IN_CHUNK]
        marks = ", ".join("?" for _ in chunk)
        rows = conn.execute(
            "SELECT ta.task_id, u.id, u.name, u.username, u.has_avatar FROM task_assignees ta "
            f"JOIN users u ON u.id = ta.user_id WHERE ta.task_id IN ({marks}) "
            "ORDER BY ta.task_id, ta.added_at, ta.rowid",
            chunk,
        ).fetchall()
        for row in rows:
            result[int(row["task_id"])].append(
                {
                    "id": row["id"],
                    "name": row["name"],
                    "username": row["username"],
                    "has_avatar": bool(row["has_avatar"]),
                }
            )
    return result


def load_blocked_by(conn: sqlite3.Connection, task_ids: Sequence[int]) -> dict[int, list[int]]:
    """TT-77: `{task id: [the ids it waits for, ascending]}`, batched as the assignees."""
    result: dict[int, list[int]] = {task_id: [] for task_id in task_ids}
    ids = list(result)
    for start in range(0, len(ids), _IN_CHUNK):
        chunk = ids[start : start + _IN_CHUNK]
        marks = ", ".join("?" for _ in chunk)
        rows = conn.execute(
            "SELECT tl.task_id, tl.blocked_by_id FROM task_links tl "
            "JOIN tasks me ON me.id = tl.task_id JOIN tasks bt ON bt.id = tl.blocked_by_id "
            f"WHERE tl.task_id IN ({marks}) AND {link_shown('bt', 'me')} "
            "ORDER BY tl.task_id, tl.blocked_by_id",
            chunk,
        ).fetchall()
        for row in rows:
            result[int(row[0])].append(int(row[1]))
    return result


def load_blocks(conn: sqlite3.Connection, task_ids: Sequence[int]) -> dict[int, list[int]]:
    """TT-80: `{task id: [the OPEN tasks that wait for it, ascending]}` (the MCP row's
    `blocks`), one query over `task_links` for a page of ids."""
    result: dict[int, list[int]] = {task_id: [] for task_id in task_ids}
    ids = list(result)
    for start in range(0, len(ids), _IN_CHUNK):
        chunk = ids[start : start + _IN_CHUNK]
        marks = ", ".join("?" for _ in chunk)
        rows = conn.execute(
            "SELECT tl.blocked_by_id, tl.task_id FROM task_links tl JOIN tasks t ON t.id = "
            "tl.task_id JOIN tasks me ON me.id = tl.blocked_by_id "
            f"WHERE tl.blocked_by_id IN ({marks}) AND {open_sql('t')} AND {link_shown('t', 'me')} "
            "ORDER BY tl.blocked_by_id, tl.task_id",
            chunk,
        ).fetchall()
        for row in rows:
            result[int(row[0])].append(int(row[1]))
    return result


def _briefs(conn: sqlite3.Connection, sql: str, task_id: int) -> list[dict[str, Any]]:
    return [
        {"id": int(row["id"]), "title": row["title"], "status": row["status"]}
        for row in conn.execute(sql, (task_id,))
    ]


def blocked_by_briefs(conn: sqlite3.Connection, task_id: int) -> list[dict[str, Any]]:
    """TT-77: the tasks this one waits for, `[{id, title, status}]`, by id."""
    return _briefs(
        conn,
        "SELECT t.id, t.title, t.status FROM task_links tl JOIN tasks t ON t.id = "
        "tl.blocked_by_id JOIN tasks me ON me.id = tl.task_id "
        f"WHERE tl.task_id = ? AND {link_shown('t', 'me')} ORDER BY t.id",
        task_id,
    )


def blocks_briefs(
    conn: sqlite3.Connection, task_id: int, *, open_only: bool = False
) -> list[dict[str, Any]]:
    """TT-77: the tasks that wait for this one (`blocks`), `[{id, title, status}]`, by id;
    `open_only` (TT-95, a delete's `waiting`): the ones still waiting."""
    still = f" AND {open_sql('t')}" if open_only else ""
    return _briefs(
        conn,
        "SELECT t.id, t.title, t.status FROM task_links tl JOIN tasks t ON t.id = "
        "tl.task_id JOIN tasks me ON me.id = tl.blocked_by_id "
        f"WHERE tl.blocked_by_id = ? AND {link_shown('t', 'me')}{still} ORDER BY t.id",
        task_id,
    )


def serialize_task(
    row: sqlite3.Row,
    assignees: list[dict[str, Any]],
    mentions: list[dict[str, Any]],
    blocked_by: list[int] | None = None,
) -> dict[str, Any]:
    """A `TASK_SELECT` row as the contract `Task`; a subtask also names its parent's title.
    `mentions` (TT-35): the people the description's `@username` handles name. TT-77:
    `blocked_by` the ids it waits for, `blocked` while one of them is open."""
    task: dict[str, Any] = {
        "id": row["id"],
        "board": row["board_slug"],
        "title": row["title"],
        "description": row["description"],
        "status": row["status"],
        "assignees": assignees,
        "creator": {
            "id": row["creator_ref_id"],
            "name": row["creator_name"],
            "username": row["creator_username"],
            "has_avatar": bool(row["creator_has_avatar"]),
        },
        "deadline": row["deadline"],
        "label": row["label"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "closed_at": row["closed_at"],
        "comments_count": int(row["comments_count"]),
        "attachments_count": int(row["attachments_count"]),
        "links_count": int(row["links_count"]),
        "blocked_by": list(blocked_by or []),
        "blocked": bool(row["blocked"]),
        "parent_id": row["parent_id"],
        "subtasks_total": int(row["subtasks_total"]),
        "subtasks_done": int(row["subtasks_done"]),
        "position": int(row["position"]),
        "revision": int(row["revision"]),
        "mentions": mentions,
    }
    if row["parent_id"] is not None:
        task["parent_title"] = row["parent_title"]
    return task


def serialize_rows(conn: sqlite3.Connection, rows: Sequence[sqlite3.Row]) -> list[dict[str, Any]]:
    """`TASK_SELECT` rows as Task objects, every assignee list, every mention list and
    every blocked_by list (TT-77) from one batched query each."""
    ids = [int(row["id"]) for row in rows]
    assignees = load_assignees(conn, ids)
    mentions = load_mentions(conn, "task", ids)
    blocked_by = load_blocked_by(conn, ids)
    return [
        serialize_task(row, assignees[i], mentions[i], blocked_by[i])
        for row, i in ((row, int(row["id"])) for row in rows)
    ]


def task_json(conn: sqlite3.Connection, row: sqlite3.Row) -> dict[str, Any]:
    """One task row as the contract `Task` object, assignees and mentions included."""
    return serialize_rows(conn, [row])[0]


# --- field validation ------------------------------------------------------


def parse_title(value: object) -> str:
    if not isinstance(value, str) or not value.strip():
        raise bad_request("title_required", "title is required")
    title = value.strip()
    if len(title) > TITLE_MAX:
        raise bad_request("title_too_long", f"title is longer than {TITLE_MAX} characters")
    return title


def parse_text(field: str, value: object, *, strip: bool = True) -> str | None:
    """Nullable free text. Blank strings are stored as null."""
    if value is None:
        return None
    if not isinstance(value, str):
        raise bad_request("bad_request", f"{field} must be a string or null")
    if not value.strip():
        return None
    return value.strip() if strip else value


def parse_deadline(value: object) -> str | None:
    if value is None or value == "":
        return None
    if isinstance(value, str) and _DATE_RE.match(value):
        try:
            date.fromisoformat(value)
        except ValueError:
            pass
        else:
            return value
    raise bad_request("bad_deadline", "deadline must be a date YYYY-MM-DD or null")


def parse_assignee_ids(
    conn: sqlite3.Connection, value: object, current: Collection[int] = ()
) -> list[int]:
    """The wanted assignee list: ids in the order given, duplicates dropped.

    `null` means an empty list. Every id that is not `current`ly assigned must
    be assignable (TT-60, app/users.py: active, or a pending teammate whose
    username is on the allowlist); ids already on the task are accepted as they
    are, so a client re-sending a whole row does not fail on someone disabled
    since. A refusal of a teammate says why (they left); any other id is "not in the
    team", whether it holds a stranger's row or nothing (review MF1: no name leaks).
    """
    if value is None:
        return []
    if not isinstance(value, list):
        raise bad_request("unknown_assignee", "assignee_ids must be a list of user ids")
    wanted: list[int] = []
    for item in value:
        if not is_row_id(item):
            raise bad_request("unknown_assignee", "assignee_ids must be ids of users")
        if item in wanted:
            continue
        if item not in current and not is_assignable(conn, item):
            user = get_user(conn, item) if is_nameable(conn, item) else None
            if user is None:
                raise bad_request("unknown_assignee", not_in_team(item))
            raise bad_request("unknown_assignee", unassignable_reason(user, by_id=True))
        wanted.append(item)
    return wanted


def board_id_for(conn: sqlite3.Connection, slug: object, seen: Seen) -> int:
    """The id of the board with this slug; `bad_board` when missing, blank or unknown,
    and a board outside `seen` (TT-93) is unknown, word for word."""
    if slug is None or (isinstance(slug, str) and not slug.strip()):
        raise bad_request("bad_board", "board is required: a slug from GET /api/boards")
    if isinstance(slug, str):
        row = conn.execute("SELECT id FROM boards WHERE slug = ?", (slug.strip(),)).fetchone()
        if row and int(row["id"]) in seen:
            return int(row["id"])
    raise bad_request("bad_board", f"unknown board {slug!r}")


def _board_given(slug: object) -> bool:
    return slug is not None and not (isinstance(slug, str) and not slug.strip())


def parse_parent_id(value: object) -> int | None:
    """`null` / absent = a top-level task; otherwise a task id, else `bad_parent`."""
    if value is None:
        return None
    if not is_row_id(value):
        raise bad_request("bad_parent", "parent_id must be the id of a top-level task or null")
    return value


def check_piece_status(status: str, parent_id: object) -> None:
    """TT-86d: Repeating is a top-level task's; on a subtask (`parent_id` set, or sent on
    the create) it would never repeat (the worker copies a parent with its pieces, and its
    `parent_id IS NULL` stays the second lock), so the write is refused whole: 400."""
    if parent_id is not None and status == REPEATING_STATUS:
        raise bad_request("bad_request", REPEATING_ON_SUBTASK)


def subtask_board_id(conn: sqlite3.Connection, parent_id: int, slug: object, seen: Seen) -> int:
    """The board of a new subtask: its parent's. Call inside the write transaction.

    `bad_parent` when the parent does not exist (or is on a board outside `seen`,
    TT-93) or is a subtask itself (one level only); a `board` that is given must name
    the parent's board, else `bad_board`. An omitted or blank `board` is inherited.
    """
    parent = conn.execute(
        "SELECT t.board_id, t.parent_id, b.slug FROM tasks t "
        "JOIN boards b ON b.id = t.board_id WHERE t.id = ?",
        (parent_id,),
    ).fetchone()
    if parent is None or int(parent["board_id"]) not in seen:
        raise bad_request("bad_parent", f"parent task #{parent_id} does not exist")
    if parent["parent_id"] is not None:
        raise bad_request(
            "bad_parent", f"task #{parent_id} is a subtask; a subtask cannot have subtasks"
        )
    board_id = int(parent["board_id"])
    if _board_given(slug) and board_id_for(conn, slug, seen) != board_id:
        raise bad_request(
            "bad_board",
            f"a subtask lives on its parent's board: omit board or send {parent['slug']!r}",
        )
    return board_id


def check_new_parent(
    conn: sqlite3.Connection, task: sqlite3.Row, parent_id: int | None, seen: Seen
) -> None:
    """A PATCH's new `parent_id` for `task` (a `tasks` row), checked inside the write
    transaction before anything is written; `None` (the task becomes top-level) always
    passes. `bad_parent` when the parent is the task itself, does not exist (or is on a
    board outside `seen`, TT-93), is a subtask (one level only) or lives on another board
    (a task's board never changes), and when the task has subtasks of its own. The
    update trigger of migration 8 holds the same three rules in the database."""
    if parent_id is None:
        return
    task_id = int(task["id"])
    if parent_id == task_id:
        raise bad_request("bad_parent", f"task #{task_id} cannot be its own parent")
    parent = conn.execute(
        "SELECT t.board_id, t.parent_id, b.slug FROM tasks t "
        "JOIN boards b ON b.id = t.board_id WHERE t.id = ?",
        (parent_id,),
    ).fetchone()
    if parent is None or int(parent["board_id"]) not in seen:
        raise bad_request("bad_parent", f"parent task #{parent_id} does not exist")
    if parent["parent_id"] is not None:
        raise bad_request(
            "bad_parent", f"task #{parent_id} is a subtask; a subtask cannot have subtasks"
        )
    if int(parent["board_id"]) != int(task["board_id"]):
        raise bad_request(
            "bad_parent",
            f"task #{parent_id} is on board {parent['slug']!r}: a subtask lives on its "
            "parent's board, and a task's board never changes",
        )
    pieces = conn.execute("SELECT COUNT(*) FROM tasks WHERE parent_id = ?", (task_id,)).fetchone()[
        0
    ]
    if pieces:
        raise bad_request(
            "bad_parent",
            f"task #{task_id} has {pieces} subtask{'' if pieces == 1 else 's'}: subtasks "
            "are one level deep, so move them out (or under the new parent) first",
        )


def parse_blocked_by(
    conn: sqlite3.Connection, value: object, task_id: int | None, seen: Seen, board_id: int
) -> list[int]:
    """TT-77: the tasks `task_id` (None: a task being created) is to wait for, ascending,
    a repeated id once; `null` or `[]` is none. Call inside the write transaction. Each
    must exist (any board, either level); at most BLOCKED_BY_MAX; never the task itself,
    nor a task that already waits for it, directly or through others (a loop). Every
    refusal is `bad_blocked_by`, the loop's naming it."""
    if value is None:
        return []
    if not isinstance(value, list):
        raise bad_request("bad_blocked_by", "blocked_by must be a list of task ids; [] clears")
    wanted: list[int] = []
    for item in value:
        if not is_row_id(item):
            raise bad_request("bad_blocked_by", "blocked_by must be a list of task ids")
        if item not in wanted:
            wanted.append(item)
    if len(wanted) > BLOCKED_BY_MAX:
        raise bad_request(
            "bad_blocked_by",
            f"a task waits for at most {BLOCKED_BY_MAX} tasks; blocked_by names {len(wanted)}",
        )
    if task_id is not None and task_id in wanted:
        raise bad_request("bad_blocked_by", f"task #{task_id} cannot wait for itself")
    for blocker in wanted:  # TT-93: a task on a board outside `seen` does not exist
        found = conn.execute(
            "SELECT t.board_id, b.private FROM tasks t JOIN boards b ON b.id = t.board_id "
            "WHERE t.id = ?",
            (blocker,),
        ).fetchone()
        if found is not None and int(found[0]) in seen and found[1] and found[0] != board_id:
            raise bad_request(
                "bad_blocked_by",
                f"blocked_by: task #{blocker} is on a private board: only a task on that "
                "board may wait for it",
            )
        if found is None or int(found[0]) not in seen:
            raise bad_request("bad_blocked_by", f"blocked_by: task #{blocker} does not exist")
    loop = _loop(conn, task_id, wanted) if task_id is not None else None
    if loop is not None:
        through = f" ({_chain(loop)}, each waits for the next)"
        raise bad_request(
            "bad_blocked_by",
            f"a loop: #{loop[0]} already waits for #{task_id}"
            f"{through if len(loop) > 2 else ''}, so #{task_id} cannot wait for #{loop[0]}",
        )
    return sorted(wanted)


def _chain(loop: Sequence[int]) -> str:
    """`#1 -> #2 -> #3`; a long chain names its first and last LOOP_ENDS ids around how many
    it leaves out."""
    named = [f"#{i}" for i in loop]
    if len(named) > 2 * LOOP_ENDS + 1:
        left_out = f"... {len(named) - 2 * LOOP_ENDS} more"
        named = [*named[:LOOP_ENDS], left_out, *named[-LOOP_ENDS:]]
    return " -> ".join(named)


def _loop(conn: sqlite3.Connection, task_id: int, wanted: Sequence[int]) -> list[int] | None:
    """The shortest chain from a wanted blocker to `task_id` through `task_links` (each
    waits for the next), found breadth-first; None when `task_id` is out of their reach."""
    came_from: dict[int, int | None] = dict.fromkeys(wanted)
    queue = list(wanted)
    for node in queue:  # the list grows while it is walked: a breadth-first queue
        if node == task_id:
            chain = [node]
            while (previous := came_from[chain[-1]]) is not None:
                chain.append(previous)
            return chain[::-1]
        rows = conn.execute(
            "SELECT blocked_by_id FROM task_links WHERE task_id = ? ORDER BY blocked_by_id",
            (node,),
        )
        for (following,) in rows.fetchall():
            if following not in came_from:
                came_from[int(following)] = node
                queue.append(int(following))
    return None


def _link_blockers(
    conn: sqlite3.Connection,
    task_id: int,
    before: Sequence[int],
    after: Sequence[int],
    actor_id: int,
    now: str,
) -> None:
    """TT-77: the rows of `task_id`'s blocked_by from `before` to `after`: the dropped ones
    go, a kept one keeps who linked it and when, a new one is the actor's, now."""
    conn.executemany(
        "DELETE FROM task_links WHERE task_id = ? AND blocked_by_id = ?",
        [(task_id, blocker) for blocker in before if blocker not in after],
    )
    conn.executemany(
        "INSERT INTO task_links (task_id, blocked_by_id, created_by, created_at) "
        "VALUES (?, ?, ?, ?)",
        [(task_id, blocker, actor_id, now) for blocker in after if blocker not in before],
    )


# --- queries ---------------------------------------------------------------


def get_task_row(conn: sqlite3.Connection, task_id: int) -> sqlite3.Row | None:
    row: sqlite3.Row | None = conn.execute(TASK_SELECT + " WHERE t.id = ?", (task_id,)).fetchone()
    return row


def require_task(conn: sqlite3.Connection, task_id: int, seen: Seen) -> sqlite3.Row:
    """The task's row; 404 when it does not exist or (TT-93) its board is outside `seen`,
    the same answer: the id's existence is the secret."""
    row = get_task_row(conn, task_id)
    if row is None or int(row["board_id"]) not in seen:
        raise not_found(f"task #{task_id}")
    return row


def _filters(
    alias: str,
    *,
    board_id: int | None,
    status: str | None,
    assignee_id: int | None,
    involved_id: int | None,
    creator_id: int | None,
    label: str | None,
    q: str | None,
    include_done: bool,
    only_done: bool,
    include_subtasks: bool,
    overdue_before: str | None = None,
    created_since: str | None = None,
    updated_since: str | None = None,
    closed_since: str | None = None,
    blocked: bool | None = None,
) -> tuple[str, list[Any]]:
    """The WHERE condition of a list (`list_tasks`) for the task `alias`, and its
    parameters. The family rule of a both-levels list without a person filter
    reads the parent through TASK_SELECT's `p`, so that branch is `t`'s alone
    (the other aliases are used with a person filter, TT-36). "Done" is closed
    (TT-38a): the fragments are parameter-free. The person filters take the task
    as the person's own (`_owns`, TT-77). TT-77: `overdue_before` (a day) keeps the open
    tasks due before it, each judged by itself; the `*_since` bounds are UTC instants
    compared with the stored stamps; `blocked` keeps the tasks that wait for an open task
    (True) or do not (False), parameter-free."""
    a = alias
    where: list[str] = []
    params: list[Any] = []
    person = assignee_id is not None or involved_id is not None or creator_id is not None
    if not include_subtasks and not person:
        where.append(f"{a}.parent_id IS NULL")
    if board_id is not None:
        where.append(f"{a}.board_id = ?")
        params.append(board_id)
    if only_done:
        where.append(closed_sql(a))
    if status is not None:
        where.append(f"{a}.status = ?")
        params.append(status)
    elif not include_done and not only_done:
        if include_subtasks and not person:
            # `p` is the parent (TASK_SELECT's LEFT JOIN); a top-level task has none.
            where.append(f"({open_sql(a)} OR ({a}.parent_id IS NOT NULL AND {open_sql('p')}))")
        else:
            where.append(open_sql(a))
    if overdue_before is not None:
        where.append(f"{open_sql(a)} AND {a}.deadline IS NOT NULL AND {a}.deadline < ?")
        params.append(overdue_before)
    for column, since in (
        ("created_at", created_since),
        ("updated_at", updated_since),
        ("closed_at", closed_since),
    ):
        if since is not None:
            where.append(f"{a}.{column} >= ?")
            params.append(since)
    if blocked is not None:
        where.append(blocked_sql(a) if blocked else f"NOT {blocked_sql(a)}")
    if assignee_id is not None:
        where.append(_owns(a))
        params.append(assignee_id)
    if involved_id is not None:
        where.append(f"({a}.creator_id = ? OR {_owns(a)})")
        params.extend([involved_id, involved_id])
    if creator_id is not None:
        where.append(f"{a}.creator_id = ?")
        params.append(creator_id)
    if label:
        where.append(f"casefold({a}.label) = ?")
        params.append(label.strip().casefold())
    if q:
        where.append(f"instr(casefold({a}.title), ?) > 0")
        params.append(q.casefold())
    return " AND ".join(where) or "1", params


def list_tasks(
    conn: sqlite3.Connection,
    *,
    board_id: int | None = None,
    status: str | None = None,
    assignee_id: int | None = None,
    involved_id: int | None = None,
    creator_id: int | None = None,
    label: str | None = None,
    q: str | None = None,
    include_done: bool = False,
    only_done: bool = False,
    include_subtasks: bool = False,
    with_context: bool = False,
    overdue_before: str | None = None,
    created_since: str | None = None,
    updated_since: str | None = None,
    closed_since: str | None = None,
    blocked: bool | None = None,
    seen: Seen,
) -> list[dict[str, Any]]:
    """Filtered tasks in board order, then the manual order (`LIST_ORDER`);
    with `only_done`, the most recently closed first (`DONE_ORDER`).

    "Done" below means closed (TT-38a): `Done` and every status that closes a task.
    `board_id` None = every board. `only_done` keeps only `Done` tasks (the
    "Done" tab) and wins over `include_done`. An explicit `status` filter is
    exact and wins over `include_done` too; with `only_done` both must hold.
    Otherwise `Done` tasks are hidden unless `include_done` is set.
    `assignee_id`: the task is the user's own (`_owns`: an assignee, and not a parent
    with an open piece of theirs, TT-77); `involved_id`: their own or created by them;
    `creator_id` (TT-39, the "I asked" view): the user created the task.

    TT-77: `overdue_before` (the team's today, `YYYY-MM-DD`) keeps the open tasks due
    before it (with `only_done` 400); `created_since` / `updated_since` / `closed_since`
    (UTC instants: the start of a Kyiv day) keep the tasks stamped at or after it, and
    `closed_since` lists closed tasks only, the most recently closed first. `blocked`:
    True keeps the tasks waiting for an open task (`blocked_by`), False the others.

    Subtasks (TT-15): top-level tasks only by default; `include_subtasks`
    gives one flat list of both levels, each subtask under its parent's place.
    A person filter (`assignee_id`, `involved_id`, `creator_id`) always includes the
    subtasks that match: "my tasks" must show them. Every other filter
    applies to a subtask like to any task, with one exception (TT-17): with
    `include_subtasks` and no person filter, hiding `Done` judges a subtask by
    its family, so an open parent comes with all its subtasks (the Done ones
    too) and a Done subtask is hidden only with its Done parent. A board's
    Open tab thus gets its tree in one request without the board's Done
    history.

    `with_context` (TT-36, the dashboard's My tasks, `mine=1`; needs
    `assignee_id`): the list also carries the frame of the person's listed
    subtasks, each such row marked `context: true` (`_with_context`).

    TT-93: only the tasks on the boards in `seen` (`visible_board_ids`), whatever else.
    """
    if overdue_before is not None and (only_done or closed_since is not None):
        raise bad_request(
            "bad_request", "overdue lists open tasks: send it without only_done or closed_since"
        )
    only_done = only_done or closed_since is not None
    filters: dict[str, Any] = {
        "board_id": board_id,
        "status": status,
        "assignee_id": assignee_id,
        "involved_id": involved_id,
        "creator_id": creator_id,
        "label": label,
        "q": q,
        "include_done": include_done,
        "only_done": only_done,
        "include_subtasks": include_subtasks,
        "overdue_before": overdue_before,
        "created_since": created_since,
        "updated_since": updated_since,
        "closed_since": closed_since,
        "blocked": blocked,
    }
    order = DONE_ORDER if only_done else LIST_ORDER
    if with_context:
        if assignee_id is None:
            raise ValueError("with_context needs assignee_id")
        hides = overdue_before is not None or _hides_done(conn, status, include_done, only_done)
        return _with_context(conn, filters, order, hides, seen)
    conditions, params = _filters("t", **filters)
    sql = f"{TASK_SELECT} WHERE {seen_sql('t.board_id', seen)} AND ({conditions}) {order}"
    return serialize_rows(conn, conn.execute(sql, params).fetchall())


def _hides_done(
    conn: sqlite3.Connection, status: str | None, include_done: bool, only_done: bool
) -> bool:
    """Whether a list with these filters lets no closed task through: an explicit status
    hides them unless it closes itself (TT-38a)."""
    if status is not None:
        return not status_closes(conn, status)
    return not include_done and not only_done


def _with_context(
    conn: sqlite3.Connection, filters: dict[str, Any], order: str, hides: bool, seen: Seen
) -> list[dict[str, Any]]:
    """My rows (the assignee's list, `filters`) plus their frame (TT-36, docs/API.md
    "My tasks"), in one statement and the list's own order:

    - the parent of a listed subtask of mine that is not listed itself (I am not
      on it, or it fails a filter), unless it is Done and the list hides Done;
    - with `include_subtasks`, the subtasks of every listed parent (mine or a
      frame) that I am not on, whatever their status: a Done piece of the plan
      is part of it. My own subtasks that the filters leave out (a Done one on
      the Open tab) stay out.

    Every frame row carries `context: true`; my rows do not have the key. `hides`:
    the list lets no closed task through (`_hides_done`); the closed fragments are
    parameter-free (TT-38a), so the positional lists carry the filters' values only.
    """
    mine_t, params_t = _filters("t", **filters)
    mine_s, params_s = _filters("s", **filters)
    open_t = f"{open_sql('t')} AND " if hides else ""
    frame = (
        f"t.parent_id IS NULL AND NOT ({mine_t}) AND {open_t}"
        f"EXISTS (SELECT 1 FROM tasks s WHERE s.parent_id = t.id AND ({mine_s}))"
    )
    conditions = [f"({mine_t})", f"({frame})"]
    params: list[Any] = [*params_t, *params_t, *params_s]
    if filters["include_subtasks"]:
        mine_p, params_p = _filters("p", **filters)
        open_p = f"{open_sql('p')} AND " if hides else ""
        piece = (
            f"t.parent_id IS NOT NULL AND NOT {_is_assignee('t')} AND (({mine_p}) OR ({open_p}"
            f"EXISTS (SELECT 1 FROM tasks s WHERE s.parent_id = p.id AND ({mine_s}))))"
        )
        conditions.append(f"({piece})")
        params.extend([filters["assignee_id"], *params_p, *params_s])
    sql = (
        f"SELECT {TASK_COLUMNS}, ({mine_t}) AS mine_row {TASK_FROM} "
        f"WHERE {seen_sql('t.board_id', seen)} AND ({' OR '.join(conditions)}) {order}"
    )
    rows = conn.execute(sql, [*params_t, *params]).fetchall()
    tasks = serialize_rows(conn, rows)
    for task, row in zip(tasks, rows, strict=True):
        if not row["mine_row"]:
            task["context"] = True
    return tasks


def list_subtasks(conn: sqlite3.Connection, parent_id: int) -> list[dict[str, Any]]:
    """A task's direct subtasks, Done ones included, in their manual order."""
    rows = conn.execute(f"{TASK_SELECT} WHERE t.parent_id = ? {SUBTASK_ORDER}", (parent_id,))
    return serialize_rows(conn, rows.fetchall())


IDS_MAX = 50  # TT-77: the tasks one `ids` list may name


def tasks_by_id(conn: sqlite3.Connection, ids: Sequence[int], seen: Seen) -> list[dict[str, Any]]:
    """TT-77, the batch read (`GET /api/tasks?ids=`, the MCP's `list_tasks(ids)`): exactly
    the named tasks that exist, any status, either level, in the order given (a repeated
    id once); the caller names the rest as missing (TT-93: a task outside `seen` too)."""
    wanted = list(dict.fromkeys(ids))[:IDS_MAX]
    if not wanted:
        return []
    marks = ", ".join("?" for _ in wanted)
    rows = conn.execute(
        f"{TASK_SELECT} WHERE t.id IN ({marks}) AND {seen_sql('t.board_id', seen)}", wanted
    ).fetchall()
    found = {int(task["id"]): task for task in serialize_rows(conn, rows)}
    return [found[task_id] for task_id in wanted if task_id in found]


# --- writes ----------------------------------------------------------------


def _add_assignees(conn: sqlite3.Connection, task_id: int, user_ids: list[int], now: str) -> None:
    """Insert in list order; the rowid keeps that order for people added in the same second."""
    conn.executemany(
        "INSERT INTO task_assignees (task_id, user_id, added_at) VALUES (?, ?, ?)",
        [(task_id, user_id, now) for user_id in user_ids],
    )


@dataclass(frozen=True)
class NewTask:
    """A task's row as a create inserts it, its fields already checked (TT-75: `create_task`
    and the copy of a Repeating task, app/repeats.py, insert through one path)."""

    board_id: int
    parent_id: int | None
    title: str
    description: str | None
    status: str
    creator_id: int
    deadline: str | None
    label: str | None
    assignee_ids: list[int]


def insert_task(
    conn: sqlite3.Connection,
    new: NewTask,
    actor_id: int | None,
    now: str,
    *,
    repeat_of: int | None = None,
    links_from: int | None = None,
) -> tuple[int, list[int]]:
    """Insert one task inside the caller's transaction: the row (the insert trigger of
    migration 10 puts it at the bottom of its level, `max + 10`), its assignees in order,
    `created` (+ `assigned` with the ids when there are any) by `actor_id`, and the link
    rows of its description (TT-21: the creator's, now). Returns (the task's id, the
    event ids); the caller queues their deliveries.

    TT-75: `repeat_of` makes the task that task's copy: a `repeated {from_id, to_id}`
    event on it comes first (silent), then the two. `links_from`: the link rows are that
    task's description's, copied with their author and time (`repeat_links`), not the
    creator's now."""
    cur = conn.execute(
        "INSERT INTO tasks (board_id, parent_id, title, description, status, "
        "creator_id, deadline, label, created_at, updated_at, closed_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            new.board_id,
            new.parent_id,
            new.title,
            new.description,
            new.status,
            new.creator_id,
            new.deadline,
            new.label,
            now,
            now,
            now if status_closes(conn, new.status) else None,
        ),
    )
    task_id = cur.lastrowid
    assert task_id is not None
    _add_assignees(conn, task_id, new.assignee_ids, now)
    event_ids: list[int] = []
    if repeat_of is not None:
        link = {"from_id": repeat_of, "to_id": task_id}
        event_ids.append(emit(conn, task_id, actor_id, "repeated", link))
    born = {"title": new.title, "status": new.status}
    event_ids.append(emit(conn, task_id, actor_id, "created", born))
    if new.assignee_ids:
        people = {"added": new.assignee_ids, "removed": []}
        event_ids.append(emit(conn, task_id, actor_id, "assigned", people))
    if links_from is None:
        sync_links(conn, task_id, None, new.description, new.creator_id, now)  # TT-21
    else:
        repeat_links(conn, links_from, task_id)
    return task_id, event_ids


def bounded_previous(text: str | None) -> tuple[str | None, bool]:
    """The previous description an `updated` event keeps (TT-42): the text as it
    was, or, over PREVIOUS_TEXT_MAX_BYTES of UTF-8, its END with a first line
    saying how many characters of the start are not kept. Returns (text, cut)."""
    if text is None:
        return None, False
    data = text.encode("utf-8")
    if len(data) <= PREVIOUS_TEXT_MAX_BYTES:
        return text, False
    # The budget leaves room for the marker line; a character split at the cut is dropped.
    tail = data[-(PREVIOUS_TEXT_MAX_BYTES - _MARKER_ROOM) :].decode("utf-8", errors="ignore")
    cut = len(text) - len(tail)
    return f"{TRUNCATED_MARKER.format(cut=cut)}\n{tail}", True


def _replay(
    conn: sqlite3.Connection, actor: User, key: str | None, request_hash: str
) -> WriteResult | None:
    """The stored answer of an Idempotency-Key seen before (inside the write lock)."""
    if key is None:
        return None
    stored = idempotency.lookup(conn, actor.id, key, request_hash)
    if stored is None:
        return None
    return WriteResult(stored.body, stored.status, (), replayed=True)


# TT-88 (owner): a task an agent creates carries its assignees and its deadline in the
# same call; nothing is derived (no parent's date, no default person). The CLI prints the
# message as it is; the MCP relays it with its hint (app/mcp/tools.py HINTS).
ASSIGNEE_REQUIRED = (
    "a task created with an api token names who does the work: take the assignees from what "
    "your person said or the task's context, else ask your person before creating"
)
DEADLINE_REQUIRED = (
    "a task created with an api token carries its deadline: take the date from what your "
    "person said or the task's context, else ask your person before creating; never invent one"
)


def _replay_seen(conn: sqlite3.Connection, replay: WriteResult, seen: Seen) -> bool:
    """TT-93: a stored create's answer goes only to a caller who sees its task's board now
    (a viewer's token repeating its session's key does not)."""
    slug = replay.body.get("board") if isinstance(replay.body, dict) else None
    row = conn.execute("SELECT id FROM boards WHERE slug = ?", (slug,)).fetchone()
    return row is not None and int(row["id"]) in seen


def _refuse_unseen(conn: sqlite3.Connection, body: dict[str, Any], seen: Seen) -> None:
    """The refusal a fresh create of this body gets from a caller who does not see its
    board (`bad_board`, a subtask's `bad_parent`), word for word; nothing is written."""
    parent_id = parse_parent_id(body.get("parent_id"))
    if parent_id is None:
        board_id_for(conn, body.get("board"), seen)
    else:
        subtask_board_id(conn, parent_id, body.get("board"), seen)
    raise bad_request("bad_board", f"unknown board {body.get('board')!r}")


def create_task(
    conn: sqlite3.Connection,
    actor: User,
    body: dict[str, Any],
    *,
    idempotency_key: str | None = None,
    dispatcher: Dispatcher | None = None,
    bearer: bool = False,
    seen: Seen,
) -> WriteResult:
    """Validate and insert a task; emit `created` (+ `assigned`, + an `updated` naming
    `blocked_by` when it waits for tasks, TT-77, + one `mentioned` per person the
    description names but the creator, TT-35); answer 201 Task.

    A key the contract does not name is 400 `unknown_field` (TT-42). With
    `parent_id` the task is a subtask: the parent is checked and the board
    inherited in the same `BEGIN IMMEDIATE` transaction as the insert, so a
    parent deleted a moment earlier is a `bad_parent`, not a dangling row.
    The insert leaves `position` out: the database trigger of migration 10
    puts the task at the bottom of its level (`max + 10`) in the same statement.

    TT-42: with an `idempotency_key` a repeat of the same request answers the
    stored 201 and creates nothing (another request under the key: 422);
    the answer, the events' outbox rows and the key are written in one
    transaction, then `dispatcher` (if any) delivers the notifications.

    TT-88: a `bearer` caller (an api token: the API's route, every MCP call) without
    assignees is 400 `assignee_required`, without a deadline 400 `deadline_required`;
    a subtask inherits no date. The website and the bot create as before.
    """
    check_fields(body, CREATE_FIELDS, TASK_FIELD_HINTS)
    key = parse_idempotency_key(idempotency_key)
    request_hash = idempotency.fingerprint("POST /api/tasks", body) if key else ""
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        replay = _replay(conn, actor, key, request_hash)
        if replay is not None:
            if _replay_seen(conn, replay, seen):
                return replay
            _refuse_unseen(conn, body, seen)  # TT-93: as a fresh create of that board would
        title = parse_title(body.get("title"))
        description = parse_text("description", body.get("description"), strip=False)
        raw_status = body.get("status")
        status = DEFAULT_STATUS if raw_status is None else parse_status(conn, raw_status)
        assignee_ids = parse_assignee_ids(conn, body.get("assignee_ids"))
        deadline = parse_deadline(body.get("deadline"))
        label = parse_text("label", body.get("label"))
        parent_id = parse_parent_id(body.get("parent_id"))
        now = now_iso()
        if parent_id is None:
            board_id = board_id_for(conn, body.get("board"), seen)
        else:
            board_id = subtask_board_id(conn, parent_id, body.get("board"), seen)
            check_piece_status(status, parent_id)
        blocked_by = parse_blocked_by(conn, body.get("blocked_by"), None, seen, board_id)
        check_assignees_see(conn, board_id, assignee_ids)  # TT-93: a private board's people
        # TT-88: what was sent is checked first, then what an agent left out
        if bearer and not assignee_ids:
            raise bad_request("assignee_required", ASSIGNEE_REQUIRED)
        if bearer and deadline is None:
            raise bad_request("deadline_required", DEADLINE_REQUIRED)
        new = NewTask(
            board_id, parent_id, title, description, status, actor.id, deadline, label, assignee_ids
        )
        task_id, event_ids = insert_task(conn, new, actor.id, now)
        if blocked_by:  # TT-77: the rows, and the history's line (told to nobody)
            _link_blockers(conn, task_id, [], blocked_by, actor.id, now)
            changes = {"blocked_by": {"from": [], "to": blocked_by}}
            payload = {"fields": ["blocked_by"], "changes": changes}
            event_ids.append(emit(conn, task_id, actor.id, "updated", payload))
        event_ids += emit_mentions(conn, task_id, actor.id, "task", task_id, description)
        queue_deliveries(conn, event_ids)
        answer = task_json(conn, require_task(conn, task_id, seen))
        if key is not None:
            idempotency.remember(conn, actor.id, key, request_hash, 201, answer)
    if dispatcher is not None:
        dispatcher.dispatch(event_ids)
    return WriteResult(answer, 201, tuple(event_ids))


def _stale(
    conn: sqlite3.Connection, task_id: int, expected: int, current: int, seen: Seen
) -> ApiError:
    """409 `stale`: the task moved on since the revision the client read; the body
    carries the task as it is now, so the client can show it and start again."""
    return ApiError(
        409,
        "stale",
        f"task #{task_id} changed since you read it (you sent revision {expected}, "
        f"it is at {current} now): nothing was written; read it again and redo the edit",
        extra={"task": task_json(conn, require_task(conn, task_id, seen))},
    )


def update_task(
    conn: sqlite3.Connection,
    actor: User,
    task_id: int,
    body: dict[str, Any],
    *,
    if_match: str | None = None,
    dispatcher: Dispatcher | None = None,
    seen: Seen,
) -> WriteResult:
    """Apply a PATCH (TT-93: 404 for a task on a board outside `seen`); answer the Task as
    it is after it (with the events it emitted).

    Events: `assigned` with `{added, removed}` when the assignee set changes
    (removals alone included), `status_changed` when the status changes, and
    one `updated` listing every other changed field. A PATCH touching several
    kinds of field emits several events. `assignee_ids` replaces the whole
    list; the same people in another order is no change. So does `blocked_by`
    (TT-77: `updated` names it with `{from, to}`, and tells nobody).

    The read of the current row and the write happen in one `BEGIN IMMEDIATE`
    transaction, so concurrent PATCHes cannot log a stale `from` or skip a
    `closed_at` flip.

    `after` (TT-26) moves the task within its level: right after that task, or
    to the top for `null`. The move itself writes no event and does not touch
    `updated_at` or the revision; it may come with any other field, and a bad
    `after` refuses the whole PATCH before anything is written.

    `parent_id` moves the task to another level of its board (`check_new_parent`:
    a subtask of that top-level task, or top-level for `null`), at the bottom of
    it, or where an `after` of the same PATCH says (a task of the NEW level). It
    is a content change: a new revision and an `updated` event naming `parent_id`
    with `{from, to}`, told to nobody (as `blocked_by`). The same parent is no
    change. A Repeating task cannot become a subtask (TT-86d).

    TT-42: a key the contract does not name is 400 `unknown_field`. A
    `revision` in the body (or `If-Match: "<n>"`) that is not the task's
    revision any more is 409 `stale` with the current task, and nothing is
    written; without one the PATCH is applied as before (unsafe for a
    read-edit-write client). Every content write bumps the revision. An
    `updated` event that changed the description keeps the previous text
    (`previous_description`, bounded, `previous_description_truncated` when
    cut).
    """
    event_ids: list[int] = []
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        current = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
        if current is None or int(current["board_id"]) not in seen:
            raise not_found(f"task #{task_id}")
        check_fields(body, PATCH_FIELDS, TASK_FIELD_HINTS)
        expected = expected_revision(body, if_match)
        moving = "after" in body
        after = parse_after(body["after"]) if moving else None

        wanted: dict[str, Any] = {}
        # The level the task is in after this PATCH: its own, or the one `parent_id` names.
        parent_id: int | None = current["parent_id"]
        if "parent_id" in body:
            parent_id = parse_parent_id(body["parent_id"])
            if parent_id != current["parent_id"]:
                check_new_parent(conn, current, parent_id, seen)
            wanted["parent_id"] = parent_id
        relevel = parent_id != current["parent_id"]
        if "title" in body:
            wanted["title"] = parse_title(body["title"])
        if "description" in body:
            wanted["description"] = parse_text("description", body["description"], strip=False)
        if "status" in body:
            wanted["status"] = parse_status(conn, body["status"])
        if "status" in body or relevel:
            # TT-86d: the status the task ends with, in the level it ends in
            check_piece_status(wanted.get("status", current["status"]), parent_id)
        added: list[int] = []
        removed: list[int] = []
        if "assignee_ids" in body:
            current_ids = task_assignee_ids(conn, task_id)
            new_ids = parse_assignee_ids(conn, body["assignee_ids"], current=current_ids)
            added = [user_id for user_id in new_ids if user_id not in current_ids]
            removed = [user_id for user_id in current_ids if user_id not in new_ids]
            check_assignees_see(conn, int(current["board_id"]), added)  # TT-93
        if "deadline" in body:
            wanted["deadline"] = parse_deadline(body["deadline"])
        if "label" in body:
            wanted["label"] = parse_text("label", body["label"])
        blockers: tuple[list[int], list[int]] | None = None
        if "blocked_by" in body:  # TT-77: the whole list; the same ids in any order: no change
            before = load_blocked_by(conn, [task_id])[task_id]
            after_ids = parse_blocked_by(
                conn, body["blocked_by"], task_id, seen, int(current["board_id"])
            )
            blockers = (before, after_ids) if before != after_ids else None
        # `after` names a task of the level the task ends in (its new parent's, when moved)
        placed = {"id": task_id, "board_id": current["board_id"], "parent_id": parent_id}
        level = check_after(conn, placed, after) if moving else None
        if expected is not None and int(current["revision"]) != expected:
            raise _stale(conn, task_id, expected, int(current["revision"]), seen)

        if level is not None and not relevel:
            move_after(conn, task_id, after, level)
        changed = {field: value for field, value in wanted.items() if current[field] != value}
        if changed or added or removed or blockers:
            event_ids = _write_changes(conn, actor, current, changed, added, removed, blockers)
            queue_deliveries(conn, event_ids)
        if level is not None and relevel:
            # the task is in its new level now (at its bottom): `after` places it there
            move_after(conn, task_id, after, level)
        answer = task_json(conn, require_task(conn, task_id, seen))
    if dispatcher is not None:
        dispatcher.dispatch(event_ids)
    return WriteResult(answer, 200, tuple(event_ids))


def _write_changes(
    conn: sqlite3.Connection,
    actor: User,
    current: sqlite3.Row,
    changed: dict[str, Any],
    added: list[int],
    removed: list[int],
    blockers: tuple[list[int], list[int]] | None = None,
) -> list[int]:
    """The UPDATE (a new revision), the assignee rows, the blocked_by rows (TT-77:
    `blockers` is (before, after)) and the events of one PATCH."""
    task_id = int(current["id"])
    event_ids: list[int] = []
    now = now_iso()
    columns = dict(changed)
    columns["updated_at"] = now
    if "status" in changed:
        # TT-38a: closed_at follows the kind; closed to closed (Done to Cancelled) keeps it.
        was_closed = status_closes(conn, current["status"])
        is_closed = status_closes(conn, changed["status"])
        if is_closed and not was_closed:
            columns["closed_at"] = now
        elif was_closed and not is_closed:
            columns["closed_at"] = None
    if "parent_id" in changed:
        # The task leaves its level for another of its board: the bottom of the new one
        # (as a new task lands, migration 10's insert trigger: `max + 10`).
        columns["position"] = POSITION_GAP + int(
            conn.execute(
                "SELECT coalesce(max(position), 0) FROM tasks "
                "WHERE board_id = ? AND parent_id IS ? AND id <> ?",
                (current["board_id"], changed["parent_id"], task_id),
            ).fetchone()[0]
        )

    # Column names come from the fixed whitelist above, never from the body.
    assignments = ", ".join([*(f"{column} = ?" for column in columns), "revision = revision + 1"])
    conn.execute(f"UPDATE tasks SET {assignments} WHERE id = ?", [*columns.values(), task_id])
    if removed:
        conn.executemany(
            "DELETE FROM task_assignees WHERE task_id = ? AND user_id = ?",
            [(task_id, user_id) for user_id in removed],
        )
    _add_assignees(conn, task_id, added, now)
    if added or removed:
        payload: dict[str, Any] = {"added": added, "removed": removed}
        event_ids.append(emit(conn, task_id, actor.id, "assigned", payload))
    if "status" in changed:
        payload = {"from": current["status"], "to": changed["status"]}
        event_ids.append(emit(conn, task_id, actor.id, "status_changed", payload))
    other_fields = [field for field in changed if field != "status"]
    if blockers is not None:
        # TT-77: the rows, and the field in the `updated` event (the fold tells nobody)
        _link_blockers(conn, task_id, blockers[0], blockers[1], actor.id, now)
        other_fields.append("blocked_by")
    if other_fields:
        changes = {
            field: {"from": current[field], "to": changed[field]}
            for field in other_fields
            if field not in ("description", "blocked_by")
        }
        if blockers is not None:
            changes["blocked_by"] = {"from": blockers[0], "to": blockers[1]}
        payload = {"fields": other_fields, "changes": changes}
        if "description" in changed:
            # TT-42: a lost edit is recoverable from the history.
            previous, cut = bounded_previous(current["description"])
            payload["previous_description"] = previous
            if cut:
                payload["previous_description_truncated"] = True
        event_ids.append(emit(conn, task_id, actor.id, "updated", payload))
    if "description" in changed:
        # TT-35: only the people this edit newly names hear of it.
        event_ids += emit_mentions(conn, task_id, actor.id, "task", task_id, changed["description"])
        # TT-21: a link the edit adds is this writer's, now; one it keeps stays as it was.
        sync_links(conn, task_id, None, changed["description"], actor.id, now)
    return event_ids


@dataclass(frozen=True)
class DeleteImpact:
    """What deleting a task takes with it (TT-45: the MCP two-step names it first).

    TT-45c: a confirm is bound to what its warning described, `fingerprint`. The
    revision alone is not enough: a new subtask or comment does not bump the
    parent's revision, so the two counts ride along; TT-20a: and the files'."""

    title: str
    subtasks: int
    comments: int  # the task's own and its subtasks'
    revision: int
    files: int = 0  # TT-20a: the family's live files, the comments' included
    # TT-95: the open tasks that wait for it (`blocks_briefs`), unblocked by the delete;
    # information for the warning, never compared
    waiting: tuple[dict[str, Any], ...] = field(default=(), compare=False)

    @property
    def fingerprint(self) -> tuple[int, int, int, int]:
        return (self.revision, self.subtasks, self.comments, self.files)

    def matches(self, now: DeleteImpact) -> bool:
        """Is `now` (the impact inside the delete's transaction) what this warning described?"""
        return self.fingerprint == now.fingerprint


@dataclass(frozen=True)
class ShownFamily:
    """What a person's confirmation showed would go with the task (TT-63, the web's delete
    dialog: `DELETE /api/tasks/{id}?expected_subtasks=N&expected_comments=M`): the number of
    subtasks and of comments of the family (the task's own and its subtasks', as
    `DeleteImpact.comments`). `delete_task` compares it inside its transaction like a
    warning's fingerprint, the revision aside (the dialog asks about the family; an edit of
    the task's fields does not stop a delete the person confirmed). Counts only, as the
    story allows: one subtask replaced by another between the two reads is not told apart
    (`DeleteImpact` carries no ids)."""

    subtasks: int
    comments: int
    files: int | None = None  # TT-20a: `expected_files`; None: not compared

    def matches(self, now: DeleteImpact) -> bool:
        if self.files is not None and self.files != now.files:
            return False
        return (self.subtasks, self.comments) == (now.subtasks, now.comments)


class ImpactChanged(Exception):
    """`delete_task(expected=...)` found the task's family not as the warning described
    it (edited, a subtask or a comment added or gone): nothing was deleted. `now` is
    what the delete would take now."""

    def __init__(self, task_id: int, now: DeleteImpact) -> None:
        super().__init__(f"task #{task_id} changed since the warning")
        self.task_id = task_id
        self.now = now


def delete_impact(conn: sqlite3.Connection, task_id: int, seen: Seen) -> DeleteImpact:
    """What `delete_task` would remove, with its one check: 404 for an unknown id (or,
    TT-93, a task on a board outside `seen`).
    Who asks does not matter (TT-55: any active person deletes any task). Reads only;
    `delete_task` calls it inside its own transaction."""
    row = conn.execute(
        "SELECT title, revision, board_id FROM tasks WHERE id = ?", (task_id,)
    ).fetchone()
    if row is None or int(row["board_id"]) not in seen:
        raise not_found(f"task #{task_id}")
    subtasks = int(
        conn.execute("SELECT COUNT(*) FROM tasks WHERE parent_id = ?", (task_id,)).fetchone()[0]
    )
    comments = int(
        conn.execute(
            "SELECT COUNT(*) FROM comments WHERE task_id IN "
            "(SELECT id FROM tasks WHERE id = ? OR parent_id = ?)",
            (task_id, task_id),
        ).fetchone()[0]
    )
    files = int(
        conn.execute(
            "SELECT COUNT(*) FROM attachments WHERE deleted_at IS NULL AND task_id IN "
            "(SELECT id FROM tasks WHERE id = ? OR parent_id = ?)",
            (task_id, task_id),
        ).fetchone()[0]
    )
    waiting = tuple(blocks_briefs(conn, task_id, open_only=True))
    return DeleteImpact(str(row["title"]), subtasks, comments, int(row["revision"]), files, waiting)


def delete_task(
    conn: sqlite3.Connection,
    actor: User,
    task_id: int,
    *,
    expected: DeleteImpact | ShownFamily | None = None,
    seen: Seen,
) -> int:
    """Remove a task for good: its events, comments and assignees go with it,
    and so do its subtasks with theirs. Returns how many subtasks went. TT-20a: the
    family's files go to the trash (`deleted_at`; their bytes stay 30 days, the sweep
    of app/attachments.py removes them), their rows are kept for a restore.

    Allowed for any active person (owner, 2026-09-24, TT-55: in a team of six
    everyone may delete everything; the protection is the client's confirmation),
    a parent with every subtask whoever they belong to, or a single subtask; an
    unknown id is 404. The existence check and every DELETE share one `BEGIN
    IMMEDIATE` transaction. No event is written (the task is gone); one log line
    records who deleted what and how many subtasks went with it.

    `expected` (TT-45c, the MCP confirm): the impact a warning described. It is
    compared in the same transaction, after the check and before any DELETE, so
    a subtask or comment committed meanwhile cannot slip in; a different
    fingerprint deletes nothing and raises `ImpactChanged` with the impact now.
    TT-63: `expected` may also be a `ShownFamily`, what the web's dialog showed
    (the counts only), compared at the same place.
    """
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        impact = delete_impact(conn, task_id, seen)
        if expected is not None and not expected.matches(impact):
            raise ImpactChanged(task_id, impact)
        subtasks = impact.subtasks
        # A task or comment that came from Monday keeps a tombstone (local_id 0)
        # instead of its id: a re-run of the import leaves it deleted, and an id
        # SQLite may hand out again never points at the Monday item (TT-06).
        conn.execute(
            "UPDATE monday_map SET local_id = 0 WHERE kind = 'comment' AND local_id IN "
            "(SELECT c.id FROM comments c JOIN tasks t ON t.id = c.task_id "
            "WHERE t.id = ? OR t.parent_id = ?)",
            (task_id, task_id),
        )
        conn.execute(
            "UPDATE monday_map SET local_id = 0 WHERE kind = 'task' AND local_id IN "
            "(SELECT id FROM tasks WHERE id = ? OR parent_id = ?)",
            (task_id, task_id),
        )
        # The mention rows (TT-35) are found through the comments: before they go; the
        # link rows (TT-21) point at the comments and the tasks: before both go.
        delete_family_mentions(conn, task_id)
        delete_family_links(conn, task_id)
        # TT-20a: the files to the trash, rows kept (no foreign key: they outlive the task).
        conn.execute(
            "UPDATE attachments SET deleted_at = ? WHERE deleted_at IS NULL AND task_id IN "
            "(SELECT id FROM tasks WHERE id = ? OR parent_id = ?)",
            (now_iso(), task_id, task_id),
        )
        # TT-77: the family's blocked_by rows both ways (the schema cascades too): a task
        # that waited for one of them waits for it no more.
        conn.execute(
            "DELETE FROM task_links WHERE task_id IN (SELECT id FROM tasks WHERE id = ? OR "
            "parent_id = ?) OR blocked_by_id IN (SELECT id FROM tasks WHERE id = ? OR "
            "parent_id = ?)",
            (task_id, task_id, task_id, task_id),
        )
        # The outbox rows point at the events (TT-42): they go first.
        conn.execute(
            "DELETE FROM notification_deliveries WHERE event_id IN (SELECT e.id FROM events e "
            "JOIN tasks t ON t.id = e.task_id WHERE t.id = ? OR t.parent_id = ?)",
            (task_id, task_id),
        )
        for table in ("events", "comments", "task_assignees"):
            # Table names come from the fixed tuple above, never from input.
            conn.execute(
                f"DELETE FROM {table} WHERE task_id IN "
                "(SELECT id FROM tasks WHERE id = ? OR parent_id = ?)",
                (task_id, task_id),
            )
        # The schema cascades too (ON DELETE CASCADE); explicit is plainer to read.
        conn.execute("DELETE FROM tasks WHERE parent_id = ?", (task_id,))
        conn.execute("DELETE FROM tasks WHERE id = ?", (task_id,))
    went = [
        f"{count} {noun}{'' if count == 1 else 's'}"
        for count, noun in ((subtasks, "subtask"), (impact.files, "file"))
        if count
    ]
    if went:
        log.info(
            "task #%d %r deleted by user #%d, with %s%s",
            task_id,
            impact.title,
            actor.id,
            " and ".join(went),
            " (the files in the trash for 30 days)" if impact.files else "",
        )
    else:
        log.info("task #%d %r deleted by user #%d", task_id, impact.title, actor.id)
    return subtasks
