"""The team's load (TT-57, TT-64): who carries what, per week or across all time.

`team_load` answers `GET /api/load` (app/api/load.py) and the MCP's `get_load`
(app/mcp/tools.py). One entry per teammate a task can go to (TT-60, app/users.py
`ASSIGNABLE_SQL`: the active people and the pending teammates, since they can be
assigned); a person with nothing is listed too, at zero.

TT-64 (owner, 2026-09-25 ~06:30: "it should show the current week"): the load is
counted over a period of the team's days, Monday to Sunday of the current week
by default (`week_of` of the team's day, the one week arithmetic of the server).
The counting rules of a period (docs/API.md, Load):

- the person's tasks of the period: their own part (`own_part`: subtasks
  included, a parent where they hold an open piece left out) with a deadline
  inside it, any status; `open` the ones not Done, `done`
  the Done ones, `overdue` the open ones with a deadline before today;
- `earlier`: their open tasks with a deadline before the period (the debt the
  current week carries), disjoint from `overdue`; `no_deadline`: their open
  tasks without a deadline (in no week);
- `boards`: `open` / `done` / `overdue` per board, every board in the boards'
  order (zeros included), so a table has one column per board;
- `tasks` by deadline then board order, `earlier_tasks` by deadline,
  `undated_tasks` in board order; the busiest first: the most `open`, then the
  most `earlier`, then by name;
- TT-70: `working_tasks`, their open tasks in the status Working on it whatever
  the deadline (before, inside or after the period, or none), by deadline then
  id, the undated last: the chip popover's "In work" group.

Without a period (`all=1`) the answer is TT-57's, timeless: `open` every open
task, `overdue` the ones past their deadline, `tasks` all of them in board
order, the most open first. "Today" is the team's day in Kyiv (app/clock.py).

One statement reads the assignments; nothing here writes.
"""

from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

from app import clock
from app.boards import Seen, list_boards, seen_sql
from app.errors import ApiError, bad_request
from app.statuses import closed_names, open_sql
from app.tasks import LIST_ORDER, own_part
from app.users import User, list_assignable_users

# The longest period `from` / `to` may span (a year and a day: a leap year's whole span).
RANGE_MAX_DAYS = 366
_DATE_RE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")

# The assignments in the lists' order (TASK_FROM's aliases: `b` the board, `p` the parent),
# so each person's tasks come out as `GET /api/tasks?assignee=<id>` lists them: TT-77, a
# parent where the person holds an open piece is that piece's frame, not theirs (`own_part`).
_ASSIGNMENTS = f"""
SELECT ta.user_id, t.id, t.title, b.slug AS board_slug, t.status, t.deadline, t.parent_id,
       t.closed_at
FROM task_assignees ta
JOIN tasks t ON t.id = ta.task_id
JOIN boards b ON b.id = t.board_id
LEFT JOIN tasks p ON p.id = t.parent_id
WHERE {own_part("t", "ta.user_id")}
"""
# TT-57: every open assignment (TT-38a: open = its status does not close the task).
LOAD_SQL = f"{_ASSIGNMENTS}AND {open_sql('t')}\n{LIST_ORDER}"
# TT-64: every open assignment, and the closed ones due inside the period.
PERIOD_SQL = (
    f"{_ASSIGNMENTS}AND ({open_sql('t')} OR (t.deadline >= ? AND t.deadline <= ?))\n{LIST_ORDER}"
)
# The lists a person's entry carries (the MCP keeps them for the `user` it names only).
TASK_LISTS = ("tasks", "earlier_tasks", "undated_tasks", "working_tasks")
# TT-70: the status of a task someone is doing now (app/config.py STATUSES). TT-38a, fork
# 4: the built-in only; a status the team added is not "in work".
WORKING_STATUS = "Working on it"


@dataclass(frozen=True)
class Period:
    """A span of the team's days, both ends included."""

    start: date
    end: date


def week_of(day: date) -> Period:
    """Monday to Sunday of the week `day` falls in: the team's week (TT-64)."""
    monday = day - timedelta(days=day.weekday())
    return Period(monday, monday + timedelta(days=6))


def _bad_range(message: str) -> ApiError:
    return bad_request("bad_range", message)


def _day(value: str, name: str) -> date:
    if _DATE_RE.fullmatch(value):
        try:
            return date.fromisoformat(value)
        except ValueError:
            pass  # 2026-02-30
    raise _bad_range(clock.zoned(f"{name} must be a date YYYY-MM-DD, a Kyiv day"))


def _given(value: str | None) -> str | None:
    return value.strip() if value is not None and value.strip() else None


def load_period(
    today: date,
    *,
    start: str | None = None,
    end: str | None = None,
    week: str | None = None,
    every: bool = False,
) -> Period | None:
    """The period a load is asked for: `start` / `end` (`from` / `to`, both or neither),
    or the week of the day `week` (the MCP's), else the week of `today`; None for
    `every` (`all`: TT-57's timeless answer). Anything else is 400 `bad_range`."""
    start, end, week = _given(start), _given(end), _given(week)
    if every:
        if start or end or week:
            raise _bad_range("all is every open task, whatever the dates: send no from, to or week")
        return None
    if week is not None:
        if start or end:
            raise _bad_range("send a week or from and to, not both")
        return week_of(_day(week, "week"))
    if start is None and end is None:
        return week_of(today)
    if start is None or end is None:
        raise _bad_range(
            clock.zoned("send both from and to (Kyiv days, both included), or neither: this week")
        )
    period = Period(_day(start, "from"), _day(end, "to"))
    if period.end < period.start:
        raise _bad_range("to is before from")
    if (period.end - period.start).days > RANGE_MAX_DAYS:
        raise _bad_range(f"from and to are at most {RANGE_MAX_DAYS} days apart")
    return period


def is_late(deadline: str | None, today: str) -> bool:
    """A deadline before today (both `YYYY-MM-DD`, so the text order is the date order)."""
    return deadline is not None and deadline < today


def _count(
    tasks: list[dict[str, Any]], today: str, closed: frozenset[str], *, done: bool
) -> dict[str, int]:
    """`open` (and with `done` the closed count: Done and the team's closing statuses,
    TT-38a) and `overdue` of a list of tasks; `closed` the closing statuses' names."""
    still = [task for task in tasks if task["status"] not in closed]
    counts = {"open": len(still)}
    if done:
        counts["done"] = len(tasks) - len(still)
    counts["overdue"] = sum(1 for task in still if is_late(task["deadline"], today))
    return counts


def _boards(
    slugs: list[str],
    tasks: list[dict[str, Any]],
    today: str,
    closed: frozenset[str],
    *,
    done: bool,
) -> list[dict[str, Any]]:
    return [
        {
            "slug": slug,
            **_count([t for t in tasks if t["board"] == slug], today, closed, done=done),
        }
        for slug in slugs
    ]


def _person(person: User) -> dict[str, Any]:
    return {
        "id": person.id,
        "name": person.name,
        "username": person.username,
        "has_avatar": person.has_avatar,
    }


def _by_deadline(tasks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """By deadline; the sort is stable, so one day's tasks keep the board order."""
    return sorted(tasks, key=lambda task: task["deadline"])


def _working(tasks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """TT-70: the ones in the status Working on it (all open), by deadline then id, the
    undated last."""
    doing = [task for task in tasks if task["status"] == WORKING_STATUS]
    return sorted(doing, key=lambda task: (task["deadline"] or "9999-12-31", task["id"]))


def team_load(
    conn: sqlite3.Connection, today: date | None, period: Period | None, seen: Seen
) -> dict[str, Any]:
    """With a `period`: `{today, from, to, people: [{id, name, username, has_avatar,
    open, done, overdue, earlier, no_deadline, boards: [{slug, open, done, overdue}],
    tasks, earlier_tasks, undated_tasks, working_tasks}]}`, each task `{id, title, board,
    status, deadline, parent_id, closed_at}`. Without one, TT-57's timeless answer: `{today,
    people: [{id, name, username, has_avatar, open, overdue, boards: [{slug, open,
    overdue}], tasks: [{id, title, board, status, deadline, parent_id}]}]}`. TT-93: the
    boards in `seen` and their tasks only."""
    day = (today or clock.team_today()).isoformat()
    slugs = [board["slug"] for board in list_boards(conn, seen)]
    on_seen = f"AND {seen_sql('t.board_id', seen)} "
    people = list_assignable_users(conn)  # by name, then id
    tasks: dict[int, list[dict[str, Any]]] = {person.id: [] for person in people}
    closed = closed_names(conn)
    if period is None:
        rows = conn.execute(LOAD_SQL.replace(_ASSIGNMENTS, _ASSIGNMENTS + on_seen, 1))
    else:
        bounds = (period.start.isoformat(), period.end.isoformat())
        rows = conn.execute(PERIOD_SQL.replace(_ASSIGNMENTS, _ASSIGNMENTS + on_seen, 1), bounds)
    for row in rows:
        listed = tasks.get(int(row["user_id"]))
        if listed is None:
            continue  # someone the tracker does not name (TT-60 review MF1): not in the load
        task = {
            "id": row["id"],
            "title": row["title"],
            "board": row["board_slug"],
            "status": row["status"],
            "deadline": row["deadline"],
            "parent_id": row["parent_id"],
        }
        if period is not None:
            task["closed_at"] = row["closed_at"]
        listed.append(task)
    if period is None:
        return {"today": day, "people": _timeless(people, tasks, slugs, day, closed)}
    return {
        "today": day,
        "from": period.start.isoformat(),
        "to": period.end.isoformat(),
        "people": _over(people, tasks, slugs, day, period, closed),
    }


def _timeless(
    people: list[User],
    tasks: dict[int, list[dict[str, Any]]],
    slugs: list[str],
    day: str,
    closed: frozenset[str],
) -> list[dict[str, Any]]:
    """TT-57: every open task of each person, the most open first (then by name)."""
    entries: list[dict[str, Any]] = []
    for person in people:
        own = tasks[person.id]
        entries.append(
            {
                **_person(person),
                **_count(own, day, closed, done=False),
                "boards": _boards(slugs, own, day, closed, done=False),
                "tasks": own,
            }
        )
    entries.sort(key=lambda entry: -entry["open"])  # stable: equal loads keep the name order
    return entries


def _over(
    people: list[User],
    tasks: dict[int, list[dict[str, Any]]],
    slugs: list[str],
    day: str,
    period: Period,
    closed: frozenset[str],
) -> list[dict[str, Any]]:
    """TT-64: each person's tasks due in the period, the debt before it and the undated;
    TT-70: the ones in work, whatever their deadline."""
    start, end = period.start.isoformat(), period.end.isoformat()
    entries: list[dict[str, Any]] = []
    for person in people:
        due: list[dict[str, Any]] = []
        earlier: list[dict[str, Any]] = []
        undated: list[dict[str, Any]] = []
        for task in tasks[person.id]:
            deadline = task["deadline"]
            if deadline is None:
                undated.append(task)  # only open ones come without a deadline (PERIOD_SQL)
            elif deadline < start:
                earlier.append(task)  # open: a Done one comes only from inside the period
            elif deadline <= end:
                due.append(task)
            # a later deadline belongs to a later week
        due = _by_deadline(due)
        entries.append(
            {
                **_person(person),
                **_count(due, day, closed, done=True),
                "earlier": len(earlier),
                "no_deadline": len(undated),
                "boards": _boards(slugs, due, day, closed, done=True),
                "tasks": due,
                "earlier_tasks": _by_deadline(earlier),
                "undated_tasks": undated,
                "working_tasks": _working(tasks[person.id]),
            }
        )
    # stable: equal loads keep the name order
    entries.sort(key=lambda entry: (-entry["open"], -entry["earlier"]))
    return entries
