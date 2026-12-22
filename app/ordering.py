"""The manual order of tasks (TT-26, owner 2026-09-24).

A board is a list its people arrange by hand. `tasks.position` orders one
LEVEL: the top-level tasks of a board, or the subtasks of one parent (Done
tasks included: they keep their place). Positions are spaced by
`POSITION_GAP`; a move takes the midpoint of its new neighbours and the whole
level is renumbered 10, 20, 30 ... only when no integer is left between them.
Every position written here is >= 1 (0 means "not placed yet", see migration
10 in app/db.py, whose insert trigger puts a new task at the bottom).

Reordering is arrangement, not a change of the task: it writes no event,
sends no notification and leaves `updated_at` alone. Any active user may
reorder any level (a board is the team's).
"""

from __future__ import annotations

import sqlite3
from collections.abc import Mapping
from typing import Any

from app.boards import Seen
from app.db import is_row_id
from app.errors import ApiError, bad_request, not_found
from app.writes import check_fields

POSITION_GAP = 10
# The one key of a PUT .../order body (TT-42: any other is 400 `unknown_field`).
ORDER_FIELDS: tuple[str, ...] = ("ids",)

_IDS_MESSAGE = "ids must be a list of task ids"


def level_positions(
    conn: sqlite3.Connection, board_id: int, parent_id: int | None
) -> dict[int, int]:
    """`{id: position}` of one level, in its order: `position`, then `id`."""
    rows = conn.execute(
        "SELECT id, position FROM tasks WHERE board_id = ? AND parent_id IS ? "
        "ORDER BY position, id",
        (board_id, parent_id),
    ).fetchall()
    return {int(row["id"]): int(row["position"]) for row in rows}


def level_ids(conn: sqlite3.Connection, board_id: int, parent_id: int | None) -> list[int]:
    """The ids of one level in its order."""
    return list(level_positions(conn, board_id, parent_id))


def renumber(conn: sqlite3.Connection, ids: list[int]) -> None:
    """Give the level `ids` the positions 10, 20, 30 ... in that order (changed rows only)."""
    conn.executemany(
        "UPDATE tasks SET position = ? WHERE id = ? AND position != ?",
        [
            (POSITION_GAP * index, task_id, POSITION_GAP * index)
            for index, task_id in enumerate(ids, start=1)
        ],
    )


def parse_ids(value: object) -> list[int]:
    """The `ids` of a reorder body: a list of task ids, each at most once.

    Linear in the list (a set tracks what was seen); the callers run it
    before they take the write lock.
    """
    if not isinstance(value, list):
        raise bad_request("bad_request", _IDS_MESSAGE)
    ids: list[int] = []
    seen: set[int] = set()
    for item in value:
        if not is_row_id(item):
            raise bad_request("bad_request", f"{_IDS_MESSAGE}; {item!r} is not one")
        if item in seen:
            raise bad_request("bad_request", f"task #{item} is listed twice")
        seen.add(item)
        ids.append(item)
    return ids


def _parse_ids_first(body: dict[str, Any]) -> tuple[list[int], ApiError | None]:
    """`parse_ids` outside the write lock; the error is raised by the caller
    only after the 404 check, so an unknown board or task still answers 404."""
    try:
        check_fields(body, ORDER_FIELDS)
        return parse_ids(body.get("ids")), None
    except ApiError as error:
        return [], error


def _describe(conn: sqlite3.Connection, task_id: int, home: int) -> sqlite3.Row | None:
    """The task, or None when it does not exist or (TT-93) lives on a private board other
    than `home`, the board of the level being ordered: a refusal never names it."""
    row: sqlite3.Row | None = conn.execute(
        "SELECT t.id, t.parent_id, b.slug FROM tasks t JOIN boards b ON b.id = t.board_id "
        "WHERE t.id = ? AND (b.id = ? OR b.private = 0)",
        (task_id, home),
    ).fetchone()
    return row


def _not_on_board(conn: sqlite3.Connection, task_id: int, slug: str, home: int) -> str:
    """Why `task_id` is not a top-level task of board `slug` (id `home`)."""
    row = _describe(conn, task_id, home)
    if row is None:
        return f"task #{task_id} does not exist"
    if row["parent_id"] is not None:
        return (
            f"task #{task_id} is a subtask of #{row['parent_id']}; order subtasks with "
            f"PUT /api/tasks/{row['parent_id']}/order"
        )
    return f"task #{task_id} is on board {row['slug']!r}, not {slug!r}"


def _not_under_parent(conn: sqlite3.Connection, task_id: int, parent_id: int, home: int) -> str:
    """Why `task_id` is not a subtask of `parent_id` (on board `home`)."""
    row = _describe(conn, task_id, home)
    if row is None:
        return f"task #{task_id} does not exist"
    if row["parent_id"] is None:
        return f"task #{task_id} is a top-level task, not a subtask of #{parent_id}"
    return f"task #{task_id} is a subtask of #{row['parent_id']}, not of #{parent_id}"


def _listed_first(level: list[int], ids: list[int]) -> list[int]:
    listed = set(ids)
    return ids + [task_id for task_id in level if task_id not in listed]


def reorder_board(
    conn: sqlite3.Connection, slug: str, body: dict[str, Any], seen: Seen
) -> list[int]:
    """`PUT /api/boards/{slug}/order`: the listed top-level tasks first, in that order,
    then every other top-level task of the board in its current relative order.

    404 for an unknown board or one outside `seen` (TT-93); then 400 `bad_request`
    when `ids` is not a list of task ids each listed once (naming the first offending item), else
    naming the first id, in list order, that is not a top-level task of this
    board (missing, a subtask, another board's). Returns the whole level's
    new order.
    """
    ids, bad_ids = _parse_ids_first(body)
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        board = conn.execute("SELECT id FROM boards WHERE slug = ?", (slug,)).fetchone()
        if board is None or int(board["id"]) not in seen:
            raise not_found(f"board {slug[:40]!r}")
        if bad_ids is not None:
            raise bad_ids
        level = level_ids(conn, int(board["id"]), None)
        members = set(level)
        for task_id in ids:
            if task_id not in members:
                raise bad_request(
                    "bad_request", _not_on_board(conn, task_id, slug, int(board["id"]))
                )
        order = _listed_first(level, ids)
        renumber(conn, order)
    return order


def reorder_subtasks(
    conn: sqlite3.Connection, parent_id: int, body: dict[str, Any], seen: Seen
) -> list[int]:
    """`PUT /api/tasks/{id}/order`: the same for the subtasks of one parent.

    404 for an unknown task or one on a board outside `seen` (TT-93); 400
    `bad_request` as above, naming the first id (in list order) that is not a subtask
    of it. A subtask has no subtasks,
    so only `[]` is accepted there.
    """
    ids, bad_ids = _parse_ids_first(body)
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        parent = conn.execute("SELECT board_id FROM tasks WHERE id = ?", (parent_id,)).fetchone()
        if parent is None or int(parent["board_id"]) not in seen:
            raise not_found(f"task #{parent_id}")
        if bad_ids is not None:
            raise bad_ids
        level = level_ids(conn, int(parent["board_id"]), parent_id)
        members = set(level)
        for task_id in ids:
            if task_id not in members:
                raise bad_request(
                    "bad_request",
                    _not_under_parent(conn, task_id, parent_id, int(parent["board_id"])),
                )
        order = _listed_first(level, ids)
        renumber(conn, order)
    return order


def parse_after(value: object) -> int | None:
    """`after` of a PATCH: a task id, or `null` for the top of the level."""
    if value is None:
        return None
    if not is_row_id(value):
        raise bad_request(
            "bad_request", "after must be the id of a task on the same board and level, or null"
        )
    return value


def check_after(
    conn: sqlite3.Connection, task: Mapping[str, Any] | sqlite3.Row, after: int | None
) -> dict[int, int]:
    """Validate a move of `task` (its `id`, `board_id` and `parent_id`: a `tasks` row, or
    the level a PATCH's `parent_id` moves it to); return that level (`level_positions`).

    `after` must be another task of the same level: the same board and the
    same parent (both top-level, or subtasks of one parent). Call inside the
    PATCH transaction, before any write, so a bad `after` refuses the whole PATCH.
    """
    level = level_positions(conn, int(task["board_id"]), task["parent_id"])
    if after is None or (after in level and after != task["id"]):
        return level
    if after == task["id"]:
        raise bad_request("bad_request", f"task #{after} cannot move after itself")
    row = _describe(conn, after, int(task["board_id"]))  # TT-93: a private one is missing
    if row is None:
        raise bad_request("bad_request", f"after: task #{after} does not exist")
    if task["parent_id"] is None:
        board = conn.execute("SELECT slug FROM boards WHERE id = ?", (task["board_id"],)).fetchone()
        if row["parent_id"] is not None:
            reason = f"#{after} is a subtask and #{task['id']} is a top-level task"
        else:
            reason = f"#{after} is on board {row['slug']!r}, #{task['id']} on {board['slug']!r}"
    elif row["parent_id"] is None:
        reason = f"#{after} is a top-level task and #{task['id']} a subtask of #{task['parent_id']}"
    else:
        reason = (
            f"#{after} is a subtask of #{row['parent_id']}, #{task['id']} of #{task['parent_id']}"
        )
    raise bad_request(
        "bad_request", f"after: a task moves within its own board and level only: {reason}"
    )


def move_after(
    conn: sqlite3.Connection, task_id: int, after: int | None, level: dict[int, int]
) -> bool:
    """Put `task_id` right after `after` (None = the top) in `level` (from `check_after`).

    Takes the midpoint between the new neighbours when there is room, else
    renumbers the level. Returns False when the task is already there.
    """
    others = [other for other in level if other != task_id]
    index = 0 if after is None else others.index(after) + 1
    order = [*others[:index], task_id, *others[index:]]
    if order == list(level):
        return False
    before = level[others[index - 1]] if index > 0 else 0
    if index == len(others):
        conn.execute("UPDATE tasks SET position = ? WHERE id = ?", (before + POSITION_GAP, task_id))
        return True
    following = level[others[index]]
    if following - before >= 2:
        conn.execute(
            "UPDATE tasks SET position = ? WHERE id = ?", ((before + following) // 2, task_id)
        )
    else:
        renumber(conn, order)
    return True
