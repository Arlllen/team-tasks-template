"""Repeating tasks (TT-75): a task in `Repeating` set Done comes back as next week's copy.

The owner, 2026-09-26: "say I had a weekly report on Thursdays; I set the status
Repeating, and when it is done a duplicate of the task is created with the status
Repeating, and the done version flies to Done" (docs/DECISIONS.md, Repeating).

- **When** (`spawn_settled`): the delivery loop's pass (app/events.py
  `retry_due_deliveries`, every 5 s), right after the ended timers are released, makes
  the copy of every task whose Done has SETTLED: a top-level task, `Done` now, closed in
  the last `LOOKBACK` (7 days), whose LATEST `status_changed` event is `{from:
  "Repeating", to: "Done"}` without `swept`, at least `repeat_settle()` old, and that has
  not repeated yet. The settle is `REPEAT_SETTLE` (20 s: the site's Undo toast lives 12 s
  from the pick and a stamp is whole seconds, so an Undo has 7 s of network), 0 when there
  is no hold (the tests), read at every call. Not in the write (an Undo would need
  a silent delete of a task), not in the fold's release (its 10-minute horizon and its
  savepoint would tie the copy to the Done's message). Nothing is held in memory: the
  first pass after a restart makes every copy that is due, within the lookback.
- **Once**: the source's silent `repeated {from_id, to_id}` event, written in the copy's
  transaction, is the guard and the record (keyed on `from_id` = the task: every copy
  carries the same event from birth with `to_id` = itself, which must not count).
  Reopening the done task and finishing it again makes no second copy; deleting next
  week's copy stops the chain (the event stays on the source). A detour through another
  status ends the repeat (the rule reads the latest change only); only the built-in Done
  repeats, a status delete's sweep (`swept`) never; a piece never repeats on its own.
- **The copy** (`_spawn`, one `BEGIN IMMEDIATE` per task, the rule read again inside
  it): the source's board, title, description, label and creator (the requester);
  status Repeating, revision 1; its assignees still in the team (`is_assignable`: a
  teammate taken out is dropped), in order; the deadline 7 days on, and a week more while
  that day is before the team's today (Kyiv, `clock.team_today`), none stays none;
  right after the source in the board's order (`move_after`); every piece in its order
  as Not Started with its title, description, label, creator, people (filtered) and
  deadline moved by the same weeks (one when the parent has none). The descriptions'
  mentions are stored (`sync_mentions`), never sent again (no `mentioned` event: everyone
  a weekly report names would hear of it every week); the link rows are copied with their
  author and time (app/links.py `repeat_links`); comments and files stay with the done
  one. The events are the completer's (the Done's actor): on the copy `repeated` first
  (silent), then `created` and `assigned`, held and told as any create; each piece its
  own `created` / `assigned`; the source gets the same `repeated` (silent).
- **Contained**: a copy that raises is rolled back whole and logged with its traceback
  once per (task, Done) (a failed scan in between forgets none of them), then quietly
  tried again at every pass while its Done is in the lookback, and given up with one last
  line when it leaves it; the other copies go on. One log line per copy: `repeats: task
  #12 -> #13 (by user #4)`.

`repeat_refs` answers the detail's two fields (`GET /api/tasks/{id}`, the MCP's
`get_task`): the task this one is the copy of, and its own copy, each only while that
task exists.
"""

from __future__ import annotations

import json
import logging
import sqlite3
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any

from app import clock, events
from app.config import DEFAULT_STATUS, DONE_STATUS, REPEATING_STATUS
from app.db import to_iso
from app.mentions import sync_mentions
from app.ordering import level_positions, move_after
from app.tasks import NewTask, insert_task
from app.users import is_assignable

log = logging.getLogger(__name__)

# How long a Done must stand before its copy is made (inside the closer's timer, whose
# minute it resets: the copy's create is a change of theirs).
REPEAT_SETTLE = timedelta(seconds=20)
# A Done older than this is out of reach (a server down for a week): the scan stays small.
LOOKBACK = timedelta(days=7)
# The one period (the owner: "a week only for now, we will see later").
PERIOD = timedelta(days=7)

# The settled Dones not repeated yet, oldest first: the task, its Done's event and actor.
# The latest `status_changed` of each task is found through `idx_events_task`; a payload
# that is not JSON never matches (CASE, so `json_extract` never reads it).
_SETTLED_SQL = f"""
SELECT t.id AS task_id, e.id AS done_id, e.actor_id AS actor_id
FROM tasks t
JOIN events e ON e.id = (
    SELECT max(c.id) FROM events c WHERE c.task_id = t.id AND c.type = 'status_changed')
WHERE t.status = '{DONE_STATUS}' AND t.parent_id IS NULL AND t.closed_at >= :lookback
  AND e.created_at <= :settled
  AND CASE WHEN json_valid(e.payload) THEN
        json_extract(e.payload, '$.from') = '{REPEATING_STATUS}'
        AND json_extract(e.payload, '$.to') = '{DONE_STATUS}'
        AND coalesce(json_extract(e.payload, '$.swept'), 0) = 0
      ELSE 0 END
  AND NOT EXISTS (
    SELECT 1 FROM events r WHERE r.task_id = t.id AND r.type = 'repeated'
      AND CASE WHEN json_valid(r.payload) THEN json_extract(r.payload, '$.from_id') = t.id
          ELSE 0 END)
"""

# The (task, Done) pairs whose failure the log already told, as of the last pass; the
# failing scan is SCAN_KEY (a task's id is never 0).
_failing: set[tuple[int, int]] = set()
SCAN_KEY = (0, 0)


@dataclass(frozen=True)
class SettledDone:
    """A task whose Done has settled and not repeated yet."""

    task_id: int
    done_id: int  # its `status_changed` event
    actor_id: int | None  # who set it Done: the copy's events are theirs


def repeat_settle() -> timedelta:
    """How long a Done must stand now: `REPEAT_SETTLE`, 0 with no hold."""
    return REPEAT_SETTLE if events.HOLD_MINUTE.total_seconds() > 0 else timedelta(0)


def settled_dones(
    conn: sqlite3.Connection,
    now: datetime,
    task_id: int | None = None,
    *,
    lookback: timedelta | None = LOOKBACK,
) -> list[SettledDone]:
    """The tasks whose copy is due at `now`, oldest Done first (`task_id`: that one only;
    `lookback=None`: however long ago the Done was)."""
    params: dict[str, Any] = {
        "lookback": to_iso(now - lookback) if lookback is not None else "",
        "settled": to_iso(now - repeat_settle()),
    }
    sql = _SETTLED_SQL
    if task_id is not None:
        sql += " AND t.id = :task_id"
        params["task_id"] = task_id
    rows = conn.execute(sql + " ORDER BY e.id", params).fetchall()
    return [
        SettledDone(
            int(row["task_id"]),
            int(row["done_id"]),
            int(row["actor_id"]) if row["actor_id"] is not None else None,
        )
        for row in rows
    ]


def next_deadline(deadline: str | None, today: date) -> tuple[str | None, int]:
    """The copy's deadline and the weeks it moved: 7 days on, and a week more while that
    day is before `today` (a report done late comes back on its weekday, never overdue at
    birth). No deadline stays none, one week."""
    day = _day(deadline)
    if day is None:
        return None, 1
    weeks = 1
    while day + weeks * PERIOD < today:
        weeks += 1
    return (day + weeks * PERIOD).isoformat(), weeks


def _day(value: str | None) -> date | None:
    if value is None:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def _moved(deadline: str | None, weeks: int) -> str | None:
    """A piece's deadline moved by the parent's weeks; none (or one that is not a date)
    stays none."""
    day = _day(deadline)
    return (day + weeks * PERIOD).isoformat() if day is not None else None


def _people(conn: sqlite3.Connection, task_id: int) -> list[int]:
    """The task's assignees in order, only those a task can still go to."""
    people = events.task_assignee_ids(conn, task_id)
    return [user_id for user_id in people if is_assignable(conn, user_id)]


def _copy_row(conn: sqlite3.Connection, row: sqlite3.Row, **fields: Any) -> NewTask:
    values: dict[str, Any] = {
        "board_id": int(row["board_id"]),
        "parent_id": row["parent_id"],
        "title": row["title"],
        "description": row["description"],
        "status": row["status"],
        "creator_id": int(row["creator_id"]),
        "deadline": row["deadline"],
        "label": row["label"],
        "assignee_ids": _people(conn, int(row["id"])),
    }
    values.update(fields)
    return NewTask(**values)


def _spawn(
    conn: sqlite3.Connection, done: SettledDone, moment: datetime, today: date
) -> tuple[int, list[int]]:
    """Next week's copy of `done`'s task and its pieces, inside the caller's transaction.
    Returns (the copy's id, every event id written, the source's `repeated` last)."""
    source = conn.execute("SELECT * FROM tasks WHERE id = ?", (done.task_id,)).fetchone()
    now = to_iso(moment)
    deadline, weeks = next_deadline(source["deadline"], today)
    new = _copy_row(conn, source, status=REPEATING_STATUS, deadline=deadline)
    copy_id, event_ids = insert_task(
        conn, new, done.actor_id, now, repeat_of=done.task_id, links_from=done.task_id
    )
    sync_mentions(conn, "task", copy_id, new.description)  # stored, never sent again
    move_after(conn, copy_id, done.task_id, level_positions(conn, new.board_id, None))
    pieces = conn.execute(
        "SELECT * FROM tasks WHERE parent_id = ? ORDER BY position, id", (done.task_id,)
    ).fetchall()
    for piece in pieces:
        piece_new = _copy_row(
            conn,
            piece,
            parent_id=copy_id,
            status=DEFAULT_STATUS,
            deadline=_moved(piece["deadline"], weeks),
        )
        piece_id, piece_events = insert_task(
            conn, piece_new, done.actor_id, now, links_from=int(piece["id"])
        )
        sync_mentions(conn, "task", piece_id, piece_new.description)
        event_ids += piece_events
    link = {"from_id": done.task_id, "to_id": copy_id}
    event_ids.append(events.emit(conn, done.task_id, done.actor_id, "repeated", link))
    events.queue_deliveries(conn, event_ids, moment)
    return copy_id, event_ids


def spawn_settled(conn: sqlite3.Connection, now: datetime | None = None) -> list[int]:
    """The loop's step: next week's copy of every settled Done (see the module doc), each
    in its own `BEGIN IMMEDIATE` with the rule read again inside it. Returns the events
    written, for the pass to dispatch (with no hold their messages are due now).
    Never raises: a copy that fails is rolled back, logged once per (task, Done) and tried
    again at the next pass, and the others go on."""
    moment = (now or datetime.now(UTC)).astimezone(UTC)
    written: list[int] = []
    failing: set[tuple[int, int]] = set()
    try:
        due = settled_dones(conn, moment)
    except Exception:
        _log_failure(failing, SCAN_KEY, "repeats: the scan for settled Dones failed")
        failing |= _failing  # nothing was tried: the failing copies stay told
        due = []
    today = clock.team_today()
    for done in due:
        key = (done.task_id, done.done_id)
        try:
            with conn:
                conn.execute("BEGIN IMMEDIATE")
                again = settled_dones(conn, moment, done.task_id)
                if not again:
                    continue  # undone, repeated or deleted since the scan
                copy_id, event_ids = _spawn(conn, again[0], moment, today)
        except Exception:
            _log_failure(
                failing,
                key,
                f"repeats: the copy of task #{done.task_id} failed (its Done: event "
                f"#{done.done_id}); nothing was written, tried again at every pass",
            )
            continue
        written += event_ids
        log.info("repeats: task #%d -> #%d (by user #%s)", done.task_id, copy_id, done.actor_id)
    _give_up(conn, moment, _failing - failing - {SCAN_KEY})
    _failing.clear()
    _failing.update(failing)
    return written


def _log_failure(failing: set[tuple[int, int]], key: tuple[int, int], message: str) -> None:
    """Log the exception being handled with its traceback, once while it keeps failing
    (the TT-73 lesson: never a traceback every 5 s)."""
    failing.add(key)
    if key not in _failing:
        log.exception(message)


def _give_up(conn: sqlite3.Connection, moment: datetime, gone: set[tuple[int, int]]) -> None:
    """The copies that failed at the last pass and were not tried at this one: those whose
    Done still stands, due but for the lookback, are given up with one last line (the
    others were made, undone, repeated or deleted meanwhile: nothing to say)."""
    for task_id, done_id in sorted(gone):
        try:
            still = settled_dones(conn, moment, task_id, lookback=None)
        except Exception:
            continue  # the scan's own failure is told by the next pass
        if still and still[0].done_id == done_id:
            log.error(
                "repeats: the copy of task #%d is given up (its Done: event #%d): it failed "
                "at every pass for %d days; nothing was written",
                task_id,
                done_id,
                LOOKBACK.days,
            )


def repeat_refs(conn: sqlite3.Connection, task_id: int) -> dict[str, int | None]:
    """`{repeated_from, repeated_as}` of one task: the task it is the copy of, and its own
    copy (the `repeated` events on it, told apart by which side names the task), each only
    while that task exists; null otherwise."""
    refs: dict[str, int | None] = {"repeated_from": None, "repeated_as": None}
    rows = conn.execute(
        "SELECT payload FROM events WHERE task_id = ? AND type = 'repeated' ORDER BY id",
        (task_id,),
    ).fetchall()
    for row in rows:
        try:
            payload = json.loads(row["payload"] or "{}")
        except json.JSONDecodeError:
            continue
        if not isinstance(payload, dict):
            continue
        from_id, to_id = payload.get("from_id"), payload.get("to_id")
        if to_id == task_id and _is_id(from_id):
            refs["repeated_from"] = from_id
        elif from_id == task_id and _is_id(to_id):
            refs["repeated_as"] = to_id
    for key, other in refs.items():
        if other is not None and not _exists(conn, other):
            refs[key] = None
    return refs


def _is_id(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _exists(conn: sqlite3.Connection, task_id: int) -> bool:
    return conn.execute("SELECT 1 FROM tasks WHERE id = ?", (task_id,)).fetchone() is not None
