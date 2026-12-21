"""Statuses (TT-38a): the tracker's one list, its rules and its three writes.

A status is stored by its NAME (docs/DECISIONS.md, Statuses): `tasks.status` keeps
`Not Started`, `Working on it`, `Stuck` and `Done` exactly as before (the event payloads,
the importer, the translations and every reader of the API with them), and a status the
team added is stored by its one name, shown as typed in every language. The `statuses`
table (migration 20) is the list: an integer id for the admin routes, the name, a colour,
whether the status closes a task, whether it is a built-in, its place.

TT-75: the built-ins are five (`BUILTIN_STATUSES`): migration 22 adds `Repeating`, open,
`indigo`, right after Not Started. A top-level task in it that someone sets `Done` comes
back as next week's copy once the Done has settled (app/repeats.py); to the list and its
rules it is a built-in like the four.

- **Closed** = the status closes the task (`closes = 1`: `Done`, and a custom status of
  that kind). Everything that hides, counts or lists finished tasks asks `closed_sql`;
  only the built-in `Done` celebrates, is the CLI's `done` and the dashboard's "Mark
  done", and gets "done N days late". `closed_at` is set exactly while the status closes
  (closed to closed keeps it), so a client may read it.
- **The default** of every create is `DEFAULT_STATUS` (`Not Started`), fixed: never "the
  first of the list", which an admin may reorder.
- **Who may**: any active person adds a status (`create_status`, idempotent by the name:
  the same name, colour and kind answers the one there, `created: false`); an admin
  renames, recolours or rekinds a custom one, reorders any, deletes a custom one
  (`update_status`, `delete_status`; the routes' `AdminUser`). The five built-ins keep
  their names, colours and kinds and are never deleted (409 `status_protected`, here:
  no trigger, the restore deletes the seed before the image's rows).
- **The name rule**: no invisible character (`_invisible`: TT-52's categories with the two
  joiners refused too, and the default-ignorable code points: a status is a label, and
  "Cancelled" plus a zero-width joiner would read exactly like "Cancelled"), 2 to 24
  characters once trimmed with inner whitespace collapsed, a letter at least; unique in
  any case (`casefold`, Cyrillic included), not a built-in's uk / ru word (a reader of
  that language would see two alike) nor a word of the dashboard's status filter
  (`overdue`, `due-week`, `due-next`). At most `CUSTOM_MAX` of the team's own.
- **A rename** moves the tasks' text in the same transaction, with no event, no revision
  bump and no `updated_at` (the label changed, not the task); the history and a fold
  still held keep the old words, true at their time.
- **A delete** of a status that tasks hold needs `into`. In one transaction: the
  admin's own held changes on those tasks are released first (`close_window`, as a
  comment releases its writer's), so they are told as their folds; then each
  task moves (`revision + 1`, `updated_at`, `closed_at` when the kind differs) with one
  `status_changed` event `{from, to, swept: true}` by the admin, stamped `notified_at`
  at its write (no outbox row: never held, never folded, never sent); then the row goes.
  After the commit the dispatcher sends the released folds. The sweep itself is told to
  nobody.
- No `admin_events` row (its `type` CHECK would need a table rebuild for acts of
  presentation): the sweep's task events and `created_by` are the record; every act
  writes one log line.
"""

from __future__ import annotations

import logging
import sqlite3
import unicodedata
from datetime import datetime
from typing import Any

from app.bot.i18n import MESSAGES
from app.config import BUILTIN_STATUSES, DEFAULT_STATUS, DONE_STATUS, REPEATING_STATUS
from app.db import is_row_id, now_iso
from app.errors import ApiError, bad_request, not_found
from app.events import close_window, emit
from app.users import User
from app.writes import Dispatcher, check_fields

log = logging.getLogger(__name__)

__all__ = [
    "BUILTIN_COLORS",
    "CUSTOM_MAX",
    "DEFAULT_STATUS",
    "DONE_STATUS",
    "PALETTE",
    "REPEATING_ON_SUBTASK",
    "clean_status_name",
    "closed_names",
    "closed_sql",
    "create_status",
    "delete_status",
    "list_statuses",
    "open_sql",
    "parse_color",
    "parse_status",
    "status_closes",
    "status_names",
    "update_status",
]

# The colours a built-in reports (TT-40: `dark` is Not Started's own fill, never offered
# for a custom status; the others are palette keys). Pixel-identical on the site (TT-75:
# Repeating's indigo has its own tokens there, like the four).
BUILTIN_COLORS: dict[str, str] = {
    "Not Started": "dark",
    "Working on it": "orange",
    "Stuck": "red",
    "Done": "green",
    "Repeating": "indigo",
}
assert tuple(BUILTIN_COLORS) == BUILTIN_STATUSES
# TT-86d: Repeating is a top-level task's (a subtask comes back with its parent's copy,
# app/repeats.py): the one text of every refusal to put a subtask in it (app/tasks.py
# `check_piece_status`, `delete_status`'s sweep).
REPEATING_ON_SUBTASK = (
    "Repeating is for a top-level task: a subtask comes back with its parent's copy"
)
# The 16 hues of Asana's palette (TT-37, _work/design/reference/asana-ui.md), by key.
PALETTE: tuple[str, ...] = (
    "none",
    "red",
    "orange",
    "yellow-orange",
    "yellow",
    "yellow-green",
    "green",
    "blue-green",
    "aqua",
    "blue",
    "indigo",
    "purple",
    "magenta",
    "hot-pink",
    "pink",
    "cool-gray",
)
# The team's own statuses, at most (fork 1: a 12-line menu with the four; 13 with
# TT-75's fifth built-in).
CUSTOM_MAX = 8
NAME_MIN = 2
NAME_MAX = 24
NAME_RULE = "2 to 24 characters on one line, with at least one letter and no invisible character"
# What a status name may not hold. TT-52's categories for a person's name (control,
# format, surrogate, line and paragraph separators), here WITHOUT its two joiners: a status
# is a label every language shows as typed, and "Cancelled" plus a zero-width joiner would
# be a second status that reads exactly like "Cancelled" (review T1). Plus the Unicode
# default-ignorable code points outside those categories, and the braille blank: they
# render as nothing (variation selectors, the combining grapheme joiner, the Hangul
# fillers, the tags).
_INVISIBLE_CATEGORIES = frozenset({"Cc", "Cf", "Cs", "Zl", "Zp"})
_INVISIBLE_RANGES: tuple[tuple[int, int], ...] = (
    (0x00AD, 0x00AD),  # soft hyphen
    (0x034F, 0x034F),  # combining grapheme joiner
    (0x061C, 0x061C),  # Arabic letter mark
    (0x115F, 0x1160),  # Hangul choseong / jungseong fillers
    (0x17B4, 0x17B5),  # Khmer inherent vowels
    (0x180B, 0x180F),  # Mongolian free variation selectors, vowel separator
    (0x200B, 0x200F),  # zero width space, non-joiner, joiner, the marks
    (0x202A, 0x202E),  # the embeddings and overrides
    (0x2060, 0x206F),  # word joiner, invisible operators, the isolates
    (0x2800, 0x2800),  # braille pattern blank
    (0x3164, 0x3164),  # Hangul filler
    (0xFE00, 0xFE0F),  # variation selectors
    (0xFEFF, 0xFEFF),  # zero width no-break space (the BOM)
    (0xFFA0, 0xFFA0),  # halfwidth Hangul filler
    (0xFFF0, 0xFFF8),
    (0x1BCA0, 0x1BCA3),  # shorthand format controls
    (0x1D173, 0x1D17A),  # musical format symbols
    (0xE0000, 0xE0FFF),  # tags, variation selectors supplement
)
# The dashboard's status filter shares its select with these words (app/static/js/views.js).
FILTER_WORDS: tuple[str, ...] = ("overdue", "due-week", "due-next")

CREATE_FIELDS: tuple[str, ...] = ("name", "color", "closes")
PATCH_FIELDS: tuple[str, ...] = ("name", "color", "closes", "after")

_SELECT = """SELECT s.id, s.name, s.color, s.closes, s.builtin, s.position,
       (SELECT COUNT(*) FROM tasks t WHERE t.status = s.name) AS tasks
FROM statuses s"""
_ORDER = "ORDER BY s.position, s.id"


# --- reads ----------------------------------------------------------------------------


def closed_sql(alias: str) -> str:
    """A parameter-free SQL condition: the status of the task `alias` closes it. The
    closing names are read once per statement (an uncorrelated IN)."""
    return f"({alias}.status IN (SELECT cs.name FROM statuses cs WHERE cs.closes = 1))"


def open_sql(alias: str) -> str:
    """The task `alias` is open: its status does not close it."""
    return f"NOT {closed_sql(alias)}"


def status_closes(conn: sqlite3.Connection, name: str) -> bool:
    """Whether the status of this exact name closes a task (an unknown name: no)."""
    row = conn.execute("SELECT closes FROM statuses WHERE name = ?", (name,)).fetchone()
    return bool(row is not None and row["closes"])


def closed_names(conn: sqlite3.Connection) -> frozenset[str]:
    """The names of the statuses that close a task."""
    rows = conn.execute("SELECT name FROM statuses WHERE closes = 1").fetchall()
    return frozenset(str(row["name"]) for row in rows)


def status_names(conn: sqlite3.Connection) -> list[str]:
    """Every status's name, in the list's order."""
    rows = conn.execute("SELECT name FROM statuses ORDER BY position, id").fetchall()
    return [str(row["name"]) for row in rows]


def _json(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": int(row["id"]),
        "name": row["name"],
        "color": row["color"],
        "closes": bool(row["closes"]),
        "builtin": bool(row["builtin"]),
        "position": int(row["position"]),
        "tasks": int(row["tasks"]),
    }


def _seen_count(conn: sqlite3.Connection, name: str, seen: frozenset[int]) -> int:
    """TT-93: the tasks holding the status on the boards in `seen` (the caller's)."""
    on = ", ".join(str(int(i)) for i in sorted(seen)) or "NULL"
    row = conn.execute(
        f"SELECT COUNT(*) FROM tasks WHERE status = ? AND board_id IN ({on})", (name,)
    ).fetchone()
    return int(row[0])


def _answer(conn: sqlite3.Connection, row: sqlite3.Row, seen: frozenset[int]) -> dict[str, Any]:
    """A status as a write answers it: `tasks` counts the caller's boards only (TT-93)."""
    return {**_json(row), "tasks": _seen_count(conn, str(row["name"]), seen)}


def _held(count: int) -> str:
    """The holders as a refusal names them: the caller's count, or no number at all when
    none of them is on the caller's boards (TT-93: a number would say they exist)."""
    return _tasks(count) if count else "tasks"


def list_statuses(conn: sqlite3.Connection, seen: frozenset[int]) -> list[dict[str, Any]]:
    """`[{id, name, color, closes, builtin, position, tasks}]` in the list's order; `tasks`
    counts every task holding the status, open and closed, subtasks included, on the
    boards in `seen` (TT-93; the ids are integers, written inline)."""
    on = ", ".join(str(int(i)) for i in sorted(seen)) or "NULL"
    counted = _SELECT.replace(
        "WHERE t.status = s.name", f"WHERE t.status = s.name AND t.board_id IN ({on})"
    )
    return [_json(row) for row in conn.execute(f"{counted} {_ORDER}").fetchall()]


def _status(conn: sqlite3.Connection, status_id: int) -> sqlite3.Row | None:
    row: sqlite3.Row | None = conn.execute(f"{_SELECT} WHERE s.id = ?", (status_id,)).fetchone()
    return row


def _require(conn: sqlite3.Connection, status_id: int) -> sqlite3.Row:
    row = _status(conn, status_id)
    if row is None:
        raise not_found(f"status {status_id}")
    return row


def _same_name(
    conn: sqlite3.Connection, name: str, besides: int | None = None
) -> sqlite3.Row | None:
    """The status whose name is `name` in any case (Python's casefold: SQLite's NOCASE
    folds ASCII only), other than `besides`."""
    wanted = name.casefold()
    for row in conn.execute(f"{_SELECT} {_ORDER}").fetchall():
        if int(row["id"]) != besides and str(row["name"]).casefold() == wanted:
            return row
    return None


def parse_status(conn: sqlite3.Connection, value: object) -> str:
    """The status a client named, matched in any case (inner spaces collapsed), or a
    built-in's uk / ru word as the site and the bot show it ("В роботі" is `Working on it`,
    TT-80; no status of the team's can take one, `_name`); returns the stored name. 400
    `bad_status` lists every name in the list's order."""
    names = status_names(conn)
    if isinstance(value, str):
        wanted = " ".join(value.split()).casefold()
        for name in names:
            if name.casefold() == wanted:
                return name
        builtin = _translations().get(wanted)
        if builtin is not None:
            return builtin
    raise bad_request("bad_status", f"status must be one of: {', '.join(names)}")


# --- the rules ------------------------------------------------------------------------


def _invisible(ch: str) -> bool:
    """A character that shows as nothing (or breaks the line) in a status's name."""
    if unicodedata.category(ch) in _INVISIBLE_CATEGORIES:
        return True
    code = ord(ch)
    return any(low <= code <= high for low, high in _INVISIBLE_RANGES)


def clean_status_name(value: object) -> str | None:
    """`value` as a status name: trimmed, inner whitespace collapsed; None when it breaks
    the rule (not text, an invisible character, not 2 to 24 characters, no letter)."""
    if not isinstance(value, str) or any(_invisible(ch) for ch in value):
        return None
    name = " ".join(value.split())
    if not NAME_MIN <= len(name) <= NAME_MAX:
        return None
    if not any(ch.isalpha() for ch in name):
        return None
    return name


def _translations() -> dict[str, str]:
    """A built-in's uk and ru words (casefolded) -> the built-in's name."""
    words: dict[str, str] = {}
    for lang in ("uk", "ru"):
        for name in BUILTIN_STATUSES:
            words[MESSAGES[lang][f"status.{name}"].casefold()] = name
    return words


def _name(value: object) -> str:
    """A status name a write may store, else 400 `bad_status_name` saying why."""
    name = clean_status_name(value)
    if name is None:
        raise bad_request("bad_status_name", f"name: {NAME_RULE}")
    folded = name.casefold()
    if folded in FILTER_WORDS:
        raise bad_request(
            "bad_status_name",
            f'"{name}" is a word of the status filter ({", ".join(FILTER_WORDS)}): '
            "pick another name",
        )
    builtin = _translations().get(folded)
    if builtin is not None:
        raise bad_request(
            "bad_status_name",
            f'"{name}" is how the built-in status "{builtin}" reads in another language: '
            "pick another name",
        )
    return name


def parse_color(value: object) -> str:
    """One of the 16 palette keys (any case), else 400 `bad_color`."""
    if isinstance(value, str) and value.strip().lower() in PALETTE:
        return value.strip().lower()
    raise bad_request("bad_color", f"color must be one of: {', '.join(PALETTE)}")


def _closes(value: object) -> bool:
    if not isinstance(value, bool):
        raise bad_request("bad_request", "closes: true (the status closes the task) or false")
    return value


def _after(value: object) -> int | None:
    if value is None:
        return None
    if is_row_id(value):
        return value
    raise bad_request("bad_request", "after: the id of another status, or null for the top")


def _kind(closes: bool) -> str:
    return "closes the task" if closes else "open"


def _tasks(count: int) -> str:
    return f"{count} task{'' if count == 1 else 's'}"


def _protected(row: sqlite3.Row, what: str) -> ApiError:
    return ApiError(
        409,
        "status_protected",
        f'"{row["name"]}" is a built-in status: {what}',
    )


def _in_use(count: int, message: str) -> ApiError:
    return ApiError(409, "status_in_use", message, extra={"tasks": count})


# --- the writes -----------------------------------------------------------------------


def create_status(
    conn: sqlite3.Connection, actor: User, body: dict[str, Any], *, seen: frozenset[int]
) -> tuple[dict[str, Any], bool]:
    """`{name, color, closes?}`: a status of the team's own, at the bottom of the list.
    Any active person. Returns (the status, created). The same name in any case with the
    same colour and kind answers that status, `created` False, and writes nothing (an
    agent's retry after a lost answer); with another colour or kind 409 `status_exists`.
    The ninth of the team's own is 409 `too_many_statuses`. One `BEGIN IMMEDIATE`."""
    check_fields(body, CREATE_FIELDS)
    name = _name(body.get("name"))
    color = parse_color(body.get("color"))
    closes = _closes(body.get("closes", False))
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        same = _same_name(conn, name)
        if same is not None:
            if same["color"] == color and bool(same["closes"]) == closes:
                return _answer(conn, same, seen), False
            raise ApiError(
                409,
                "status_exists",
                f'a status named "{same["name"]}" exists ({same["color"]}, '
                f"{_kind(bool(same['closes']))}): send its colour and kind to get it, "
                "or pick another name",
            )
        custom = int(conn.execute("SELECT COUNT(*) FROM statuses WHERE builtin = 0").fetchone()[0])
        if custom >= CUSTOM_MAX:
            raise ApiError(
                409,
                "too_many_statuses",
                f"the team has {CUSTOM_MAX} statuses of its own, the most there may be: "
                "an admin deletes one first",
            )
        last = conn.execute("SELECT coalesce(max(position), 0) FROM statuses").fetchone()[0]
        cur = conn.execute(
            "INSERT INTO statuses (name, color, closes, builtin, position, created_by, "
            "created_at) VALUES (?, ?, ?, 0, ?, ?, ?)",
            (name, color, int(closes), int(last) + 10, actor.id, now_iso()),
        )
        assert cur.lastrowid is not None
        answer = _answer(conn, _require(conn, int(cur.lastrowid)), seen)
    log.info("statuses: user #%d added %r (%s, %s)", actor.id, name, color, _kind(closes))
    return answer, True


def update_status(
    conn: sqlite3.Connection,
    actor: User,
    status_id: int,
    body: dict[str, Any],
    *,
    seen: frozenset[int],
) -> dict[str, Any]:
    """An admin's change (the route's `AdminUser`): any of `name`, `color`, `closes` of a
    custom status, `after` (a status id, or null for the top) of any. A built-in's name,
    colour or kind is 409 `status_protected`; a `closes` change while tasks hold the
    status is 409 `status_in_use` (with `tasks`: `closed_at` must stay true); a name
    another status has in any case is 409 `status_exists`. A rename moves the tasks'
    text in the same transaction (no event, no revision, no `updated_at`); a move
    renumbers the list 10, 20, 30 ... Every check runs before the first write. Returns
    the status as it is after."""
    check_fields(body, PATCH_FIELDS)
    if not body:
        raise bad_request("bad_request", "send name, color, closes or after")
    name = _name(body["name"]) if "name" in body else None
    color = parse_color(body["color"]) if "color" in body else None
    closes = _closes(body["closes"]) if "closes" in body else None
    moving = "after" in body
    after = _after(body["after"]) if moving else None
    done: list[str] = []
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        row = _require(conn, status_id)
        old = str(row["name"])
        builtin = bool(row["builtin"])
        held = int(row["tasks"])
        new_name = name if name is not None and name != old else None
        if new_name is not None:
            if builtin:
                raise _protected(row, "its name stays")
            other = _same_name(conn, new_name, besides=status_id)
            if other is not None:
                raise ApiError(
                    409,
                    "status_exists",
                    f'a status named "{other["name"]}" exists: pick another name',
                )
        new_color = color if color is not None and color != row["color"] else None
        if new_color is not None and builtin:
            raise _protected(row, "its colour stays")
        new_kind = closes if closes is not None and closes != bool(row["closes"]) else None
        if new_kind is not None:
            if builtin:
                raise _protected(row, "whether it closes the task stays")
            if held:
                shown = _seen_count(conn, old, seen)  # TT-93: the caller's count
                raise _in_use(
                    shown,
                    f'{_held(shown)} hold the status "{old}": whether it closes the task '
                    "cannot change while tasks hold it",
                )
        if after is not None and (after == status_id or _status(conn, after) is None):
            raise bad_request("bad_request", f"after: {after} is not the id of another status")
        if new_name is not None:
            # The status first: the tasks' update is checked against the new name.
            conn.execute("UPDATE statuses SET name = ? WHERE id = ?", (new_name, status_id))
            conn.execute("UPDATE tasks SET status = ? WHERE status = ?", (new_name, old))
            done.append(f"renamed to {new_name!r} ({_tasks(held)})")
        if new_color is not None:
            conn.execute("UPDATE statuses SET color = ? WHERE id = ?", (new_color, status_id))
            done.append(f"colour {new_color}")
        if new_kind is not None:
            conn.execute("UPDATE statuses SET closes = ? WHERE id = ?", (int(new_kind), status_id))
            done.append(_kind(new_kind))
        if moving:
            rows = conn.execute("SELECT id FROM statuses ORDER BY position, id").fetchall()
            order = [int(r["id"]) for r in rows if int(r["id"]) != status_id]
            order.insert(0 if after is None else order.index(after) + 1, status_id)
            conn.executemany(
                "UPDATE statuses SET position = ? WHERE id = ?",
                [(10 * (index + 1), sid) for index, sid in enumerate(order)],
            )
            done.append("to the top" if after is None else f"after status #{after}")
        answer = _answer(conn, _require(conn, status_id), seen)
    log.info("statuses: user #%d changed %r: %s", actor.id, old, "; ".join(done) or "nothing")
    return answer


def delete_status(
    conn: sqlite3.Connection,
    actor: User,
    status_id: int,
    into: int | None = None,
    *,
    dispatcher: Dispatcher | None = None,
    now: datetime | None = None,
    seen: frozenset[int],
) -> dict[str, Any]:
    """An admin's delete of a custom status (a built-in's is 409 `status_protected`).

    Tasks holding it need `into`, the id of the status they move to (without it 409
    `status_in_use` with `tasks: N`; an `into` that is no other status is 400
    `bad_status`; `into` Repeating while a subtask holds it is 400 `bad_request`,
    `REPEATING_ON_SUBTASK`). One `BEGIN IMMEDIATE`: the admin's own held changes on those tasks
    are released first (`close_window`, at `now`), then each task moves with its stamped
    `status_changed {from, to, swept: true}` event (see the module doc), then the row
    goes. After the commit the released folds are dispatched. Returns `{deleted, moved,
    into}`: the status as it was (its `tasks` the ones it held), how many tasks moved,
    the status they went to as it is now (null without `into`)."""
    carriers: list[int] = []
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        row = _require(conn, status_id)
        if row["builtin"]:
            raise _protected(row, "it is never deleted")
        name = str(row["name"])
        target: sqlite3.Row | None = None
        if into is not None:
            target = _status(conn, into) if into != status_id else None
            if target is None:
                raise bad_request(
                    "bad_status",
                    f"into: {into} is not the id of another status (GET /api/statuses)",
                )
        held = [
            int(r["id"])
            for r in conn.execute("SELECT id FROM tasks WHERE status = ? ORDER BY id", (name,))
        ]
        shown = _seen_count(conn, name, seen)  # TT-93: every number the caller's boards'
        if held and target is None:
            raise _in_use(
                shown,
                f'{_held(shown)} hold the status "{name}": send into, the id of the '
                "status they move to (GET /api/statuses)",
            )
        if target is not None and str(target["name"]) == REPEATING_STATUS:
            piece = conn.execute(
                "SELECT 1 FROM tasks WHERE status = ? AND parent_id IS NOT NULL LIMIT 1", (name,)
            ).fetchone()
            if piece is not None:  # nothing moved, the row kept, nothing released
                raise bad_request("bad_request", REPEATING_ON_SUBTASK)
        before = {**_json(row), "tasks": shown}
        if target is not None and held:
            carriers = _sweep(conn, actor, held, row, target, now)
        conn.execute("DELETE FROM statuses WHERE id = ?", (status_id,))
        answer = {
            "deleted": before,
            "moved": shown if target is not None else 0,
            "into": _answer(conn, _require(conn, int(target["id"])), seen) if target else None,
        }
    if dispatcher is not None:
        dispatcher.dispatch(carriers)
    if target is not None:
        log.info(
            "statuses: user #%d deleted %r into %r (%s)",
            actor.id,
            name,
            str(target["name"]),
            _tasks(len(held)),
        )
    else:
        log.info("statuses: user #%d deleted %r (no task held it)", actor.id, name)
    return answer


def _sweep(
    conn: sqlite3.Connection,
    actor: User,
    held: list[int],
    row: sqlite3.Row,
    target: sqlite3.Row,
    now: datetime | None,
) -> list[int]:
    """The delete's move of the tasks (inside its transaction). Returns the carriers of
    the admin's folds it released, for the dispatcher after the commit."""
    carriers: list[int] = []
    for task_id in held:
        # The admin's own held changes first: the stamped event below is a boundary of
        # their fold, and a fold behind a boundary is never told.
        carriers += close_window(conn, task_id, actor.id, now)
    old = str(row["name"])
    new = str(target["name"])
    closing = bool(target["closes"])
    flips = closing != bool(row["closes"])
    stamp = now_iso()
    for task_id in held:
        if flips:
            conn.execute(
                "UPDATE tasks SET status = ?, revision = revision + 1, updated_at = ?, "
                "closed_at = ? WHERE id = ?",
                (new, stamp, stamp if closing else None, task_id),
            )
        else:
            conn.execute(
                "UPDATE tasks SET status = ?, revision = revision + 1, updated_at = ? WHERE id = ?",
                (new, stamp, task_id),
            )
        payload = {"from": old, "to": new, "swept": True}
        event_id = emit(conn, task_id, actor.id, "status_changed", payload)
        # Stamped at its write: no outbox row, never held, never folded, never sent.
        conn.execute("UPDATE events SET notified_at = created_at WHERE id = ?", (event_id,))
    return carriers
