"""The tracker's tools (TT-45): one declaration table, the handlers, the error envelope.

Every handler is synchronous and calls the service layer (`app/tasks.py`,
`app/comments.py`, `app/ordering.py`), never an HTTP route, so a tool gets the
guarantees of TT-42 (unknown fields refused, the revision check, idempotent
creates, the notification outbox) from the same functions the REST API uses.
The acting person is the token's owner: nothing marks a write as an agent's.

Outputs are compact: a task row (TT-77, one fixed shape, `row`) is its id, board, title,
status, people as `@username`, the deadline and whether it is overdue, whether it waits
for an open task (`blocked`), the ids it waits for (`blocked_by`) and of the open tasks
that wait for it (`blocks`, TT-80; `get_task` names them), the label, the parent, the
counts (subtasks `{done, total}`, comments, files, links, the description's length),
`created_at`, `updated_at`, `closed_at` and the revision, every empty key left out; a
`list_tasks` page ends before the budget. The description and the comments only in
`get_task` (and in `list_tasks(ids)`), with the people their `@username` handles name
(`mentions`, TT-35: the server parses the texts, a tool takes them as they are). TT-21:
`search_tasks` / `get_task_links` answer what `GET /api/search` / `GET
/api/tasks/{id}/links` answer (app/search.py, app/links.py), compact. TT-20a:
`get_task` lists every file of the task (`files`, absolute urls), `list_tasks` rows
count them (`files: N`), `delete_task`'s warning names them; `attach_file` (TT-94) takes
one file as base64 down the API's multipart path (the door's 256 KB bound it: a bigger
file goes with the CLI). `update_tasks` (TT-79b) is
`update_task` for up to 50 items in one call, each its own write and result. Errors are
a tool result with `isError` and a body `{ok: false, code, message, retryable,
result_unknown, hint}`. A stale kit
(TT-58) gets one more key on every answer, errors included: the flag `kit`, `{yours,
latest, stale: true}` (TT-77; get_contract's carries the notice).
"""

from __future__ import annotations

import json
import logging
import re
import secrets
import sqlite3
import threading
import time
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta
from types import TracebackType
from typing import Any, Literal
from urllib.parse import parse_qs

import jsonschema
from mcp import types

from app import clock
from app.attachments import FileBatch, add_task_files, decode_base64, task_files
from app.boards import Seen, create_board, visible_board_ids
from app.comments import add_comment, list_comments, list_events
from app.config import Settings
from app.db import MAX_ROW_ID, connect, is_row_id
from app.errors import ApiError, bad_request
from app.events import Notifier, task_assignee_ids, task_link, write_recipients
from app.links import extract as extract_links
from app.links import load_links, url_of
from app.load import TASK_LISTS, Period, is_late, load_period, team_load
from app.mcp.contract import BEAUTIFY_FACT, KitState, build_contract
from app.ordering import level_ids, reorder_board, reorder_subtasks
from app.repeats import repeat_refs
from app.search import parse_search, search, since_bound
from app.statuses import parse_status
from app.tasks import (
    IDS_MAX,
    DeleteImpact,
    ImpactChanged,
    blocked_by_briefs,
    blocks_briefs,
    board_id_for,
    create_task,
    delete_impact,
    delete_task,
    list_subtasks,
    list_tasks,
    load_blocks,
    require_task,
    task_json,
    tasks_by_id,
    update_task,
)
from app.users import (
    User,
    get_user,
    is_nameable,
    list_assignable_users,
    list_unassignable_users,
    not_in_team,
    unassignable_reason,
)
from app.writes import Dispatcher, WriteResult, check_fields

log = logging.getLogger(__name__)

DEFAULT_LIMIT = 50
MAX_LIMIT = 100
# The backstop for one answer (writer-ide's lesson: a fat answer is spilled to a
# file and the agent chokes): any tool answers over it with `over_budget`.
BUDGET_CHARS = 32_000
DESCRIPTION_MAX = 20_000  # the task a `stale` error carries
# get_task (TT-45c): a long task fits by default; `full` lifts both cuts.
DESCRIPTION_CUT = 4_000
COMMENTS_DEFAULT = 20
COMMENTS_MAX = 200
PARENT_DESCRIPTION_MAX = 1_500
LINKS_MAX = 20
CONFIRM_TTL_S = 600
# search_tasks (TT-21) and list_tasks (TT-77): the hits / rows a page shows stop before the
# budget (the rest: the answer's own keys and a stale kit's field), and `next_offset`
# names the first one left out. A search page is 20 hits by default, 50 at most.
SEARCH_DEFAULT = 20
SEARCH_MAX = 50
SEARCH_ROOM = BUDGET_CHARS - 2_000
# update_tasks (TT-79b): the items of one call, as many as `ids` reads
UPDATES_MAX = IDS_MAX
# get_task's `history` (TT-80): the newest N changes, each entry at most this many characters
# as compact JSON (a long text cut with an ellipsis, never a key dropped)
HISTORY_MAX = 50
HISTORY_ENTRY_MAX = 200
# get_load's `weeks`: a series of whole weeks
WEEKS_MAX = 6

_DMY = re.compile(r"^(\d{1,2})\.(\d{1,2})\.(\d{4})$")
_WORD = re.compile(r"[^\W_]+")  # a run of letters or digits (TT-60, `_words`)
_RETRYABLE = frozenset({429, 500, 502, 503, 504})

HINTS: dict[str, str] = {
    "stale": "the task changed since you read it; `task` is how it is now: redo the edit "
    "on that text and send its revision",
    "idempotency_mismatch": "use a new idempotency_key for a new operation; repeat a key only "
    "to retry the very same call",
    "unknown_field": "fix the argument's name (the message names the closest); never drop it",
    "not_found": "ids are never reused: a deleted task is gone; list_tasks finds the current ones",
    # create_board refuses a member (TT-106); attach_file another's comment
    "forbidden": "your person may not do this; tell them what was refused",
    "bad_board": "the board slugs are in get_contract (boards)",
    "unknown_assignee": "name people by @username; get_contract lists them (people); when "
    "the message says why a person cannot be assigned (they left the team), tell your person",
    "ambiguous_person": "name the person by @username; get_contract lists them (people)",
    # TT-93: a private board's task goes to its viewers and the admin only
    "assignee_cannot_see": "that person cannot see the task's board: pick one of its people, "
    "or tell your person who was refused",
    "bad_status": "the statuses are in get_contract (statuses)",
    "bad_deadline": "send a date YYYY-MM-DD (or DD.MM.YYYY), or null to clear it",
    "bad_parent": "parent_id must be a top-level task of the same board: a subtask cannot "
    "have subtasks, and a task with subtasks cannot become one",
    # TT-88: the message says where the people and the date come from
    "assignee_required": "send assignees (@usernames) in this same create_task, from what "
    "your person said or the task's context",
    "deadline_required": "send deadline (DD.MM.YYYY) in this same create_task, from what your "
    "person said or the task's context; never a date of your own",
    # TT-77
    "bad_blocked_by": "blocked_by is the whole list of task ids to finish first: existing "
    "tasks, at most 10, not the task itself, no loop (the message names it); [] clears",
    "too_many_requests": "wait retry_after_s seconds, then call again",
    # TT-94: attach_file's own refusals
    "bad_base64": "content_base64 is the file's bytes in standard base64 (A-Z a-z 0-9 + /, "
    "= padding), nothing before them (no data: prefix)",
    "no_extension": "send filename with its extension (report.html, shot.png): the type of a "
    "text or a page is read by it",
    "empty_file": "content_base64 carries the file's bytes; an empty file is not stored",
    # TT-62 F2 (owner): the confirm is the speed bump; no second confirmation by the person
    "confirm_invalid": "call delete_task without confirm to get a new one (it says what goes), "
    "then call again with it",
    "confirm_expired": "call delete_task without confirm to get a new one (it says what goes), "
    "then call again with it",
    "confirm_stale": "the task changed since the warning and nothing was deleted: read what "
    "goes now and call again with the new confirm",
    "over_budget": "narrow the call: get_task takes a smaller comments_limit or history, "
    "without full, and pages back with comments_before (the smallest comment id you saw)",
    "unknown_tool": "the tools are in tools/list; get_contract first",
    "internal_error": "the server failed; retry a create, comment or file with the SAME "
    "idempotency_key; read the task before redoing an edit",
}
DEFAULT_HINT = "fix the arguments and call again"


# --- the environment of one call -----------------------------------------------------


@dataclass(frozen=True)
class Confirm:
    task_id: int
    user_id: int
    until: float
    warned: DeleteImpact  # what the warning described (TT-45c)


@dataclass
class ConfirmStore:
    """One-time confirmations of `delete_task` (TT-45): bound to the task, the person and
    what the warning described (TT-45c), valid CONFIRM_TTL_S seconds, used once. In
    memory: a restart forgets them, and the agent simply asks again (the first call
    deletes nothing)."""

    ttl_s: float = CONFIRM_TTL_S
    clock: Callable[[], float] = time.monotonic
    _items: dict[str, Confirm] = field(default_factory=dict)
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def issue(self, task_id: int, user_id: int, warned: DeleteImpact) -> str:
        token = secrets.token_urlsafe(18)
        now = self.clock()
        with self._lock:
            for key in [k for k, item in self._items.items() if item.until <= now]:
                del self._items[key]
            self._items[token] = Confirm(task_id, user_id, now + self.ttl_s, warned)
        return token

    def take(self, token: str, task_id: int, user_id: int) -> DeleteImpact:
        """Consume the token for this task and person and return what its warning
        described, else 400 `confirm_invalid` / `confirm_expired`. A token of another
        task or person is refused and kept."""
        with self._lock:
            entry = self._items.get(token)
            if entry is None:
                raise ApiError(
                    400,
                    "confirm_invalid",
                    "this confirm is unknown or already used: nothing was deleted",
                )
            if entry.user_id != user_id:
                raise ApiError(400, "confirm_invalid", "this confirm was issued to another person")
            if entry.task_id != task_id:
                raise ApiError(
                    400,
                    "confirm_invalid",
                    f"this confirm was issued for task #{entry.task_id}, not #{task_id}",
                )
            del self._items[token]
            if entry.until <= self.clock():
                raise ApiError(
                    400,
                    "confirm_expired",
                    f"this confirm expired ({int(self.ttl_s // 60)} minutes): nothing was deleted",
                )
            return entry.warned


@dataclass(frozen=True)
class ToolEnv:
    settings: Settings
    user: User
    notifier: Notifier
    confirms: ConfirmStore
    # Schedules a callable to run after the HTTP answer went out (the notifications).
    defer: Callable[..., Any] | None = None
    # TT-58: the kit the request came with (None: no door in front, as in a unit call).
    kit: KitState | None = None

    def dispatcher(self) -> Dispatcher:
        return Dispatcher(
            self.settings.db_path, self.notifier, self.settings.public_url, self.defer
        )

    def link(self, task_id: int) -> str:
        return task_link(self.settings.public_url, task_id)

    def seen(self, conn: sqlite3.Connection) -> Seen:
        """TT-93: the boards every tool sees. The MCP is bearer only (app/mcp/server.py), so
        the public boards, whoever the token acts for, the admin included."""
        return visible_board_ids(conn, self.user, bearer=True)


class RollbackConnection(sqlite3.Connection):
    """A dry run's connection: `with conn:` rolls back instead of committing, after
    noting who the write's notifications would reach (TT-71: `write_recipients`)."""

    events_before: int = 0
    notified: tuple[int, ...] = ()

    def __exit__(
        self,
        type: type[BaseException] | None,
        value: BaseException | None,
        traceback: TracebackType | None,
        /,
    ) -> Literal[False]:
        if type is None:
            rows = self.execute(
                "SELECT id FROM events WHERE id > ? ORDER BY id", (self.events_before,)
            ).fetchall()
            self.notified = tuple(write_recipients(self, [int(row[0]) for row in rows]))
        self.rollback()
        return False


def _dry_run(
    settings: Settings, write: Callable[[sqlite3.Connection], WriteResult]
) -> tuple[WriteResult, tuple[int, ...]]:
    conn = connect(settings.db_path, factory=RollbackConnection)
    assert isinstance(conn, RollbackConnection)
    try:
        conn.events_before = int(
            conn.execute("SELECT coalesce(max(id), 0) FROM events").fetchone()[0]
        )
        result = write(conn)
        return result, conn.notified
    finally:
        conn.close()


# --- people, dates and the compact shapes ---------------------------------------------


def _who(person: Mapping[str, Any] | None) -> str | None:
    if person is None:
        return None
    username = person.get("username")
    return f"@{username}" if username else str(person.get("name"))


def _user_who(user: User) -> str:
    return f"@{user.username}" if user.username else user.name


def _names(conn: sqlite3.Connection, user_ids: Sequence[int]) -> list[str]:
    names: list[str] = []
    for user_id in user_ids:
        user = get_user(conn, user_id)
        if user is not None:
            names.append(_user_who(user))
    return names


def _notified(conn: sqlite3.Connection, event_ids: Sequence[int]) -> list[str]:
    """Who the write's notifications go to: the rows it queued, and for a change held
    for its person's minute who WILL hear when it ends."""
    return _names(conn, write_recipients(conn, event_ids))


def _words(name: str) -> set[str]:
    """The words a name may be found by: split at spaces, and at anything that is not a
    letter or a digit (`Kateryna "Katia"` -> kateryna, katia)."""
    folded = name.casefold()
    return set(folded.split()) | set(_WORD.findall(folded))


def _by_name(people: Sequence[User], folded: str) -> list[User]:
    """The start of the name, else the start of a word in it."""
    hits = [p for p in people if p.name.casefold().startswith(folded)]
    if hits:
        return hits
    return [p for p in people if any(w.startswith(folded) for w in _words(p.name))]


def _by_username(people: Sequence[User], folded: str) -> list[User]:
    if not folded:
        return []  # "@" alone is nobody's username (a person without one included)
    return [p for p in people if (p.username or "").casefold() == folded]


def _why_not(others: Sequence[User], *, by_id: bool = False) -> ApiError:
    """TT-60: the person is in the tracker but cannot be given a task: say why."""
    reasons = "; ".join(unassignable_reason(u, by_id=by_id) for u in others[:3])
    return bad_request("unknown_assignee", reasons)


def resolve_person(
    conn: sqlite3.Connection, me: User, value: object, also: Sequence[int] = ()
) -> int:
    """`@username`, `me`, a user id, or the start of a name -> the id of a person a task
    can go to (TT-60: active, or a pending teammate, app/users.py).

    `@x` is a username first; one that is nobody's falls back to the name, so `@Katia`
    finds Kateryna "Katia" (TT-60). A text that finds only teammates who cannot be given
    a task (they left) is refused with the reason; anyone the tracker does not name (a
    stranger waiting for an admin, a row kept by name alone) is nobody: "matches nobody
    in the team", "user N is not in the team" (review MF1).
    `also`: ids that count although not assignable (a task's current assignees, so an
    unchanged list resends them as they are)."""
    if isinstance(value, bool) or not isinstance(value, int | str):
        raise bad_request("unknown_assignee", "a person is an @username, a user id or a name")
    people = list_assignable_users(conn)
    for extra in also:
        if all(person.id != extra for person in people):
            user = get_user(conn, extra)
            if user is not None:
                people.append(user)
    text = str(value).strip()
    if isinstance(value, int) or text.isdigit():
        wanted = int(text)
        if any(person.id == wanted for person in people):
            return wanted
        nameable = 0 < wanted <= MAX_ROW_ID and is_nameable(conn, wanted)
        user = get_user(conn, wanted) if nameable else None
        if user is None:
            raise bad_request("unknown_assignee", not_in_team(wanted))
        raise _why_not([user], by_id=True)
    if text.casefold() == "me":
        return me.id
    folded = text.removeprefix("@").casefold()
    if not folded:
        raise bad_request("unknown_assignee", "a person is an @username, a user id or a name")
    listed = {person.id for person in people}
    others = [u for u in list_unassignable_users(conn) if u.id not in listed]
    matches = _by_username(people, folded)
    if not matches and text.startswith("@"):
        gone = _by_username(others, folded)  # the username of someone who cannot be assigned
        if gone:
            raise _why_not(gone)
    if not matches:
        matches = _by_name(people, folded)
    if len(matches) == 1:
        return matches[0].id
    if not matches:
        gone = _by_username(others, folded) or _by_name(others, folded)
        if gone:
            raise _why_not(gone)
        raise bad_request("unknown_assignee", f"{text[:40]!r} matches nobody in the team")
    listed_text = ", ".join(f"{_user_who(p)} ({p.name})" for p in matches[:6])
    raise bad_request("ambiguous_person", f"{text[:40]!r} matches several people: {listed_text}")


def resolve_author(conn: sqlite3.Connection, me: User, value: object) -> int:
    """search_tasks's `by` (TT-21): `@username`, `me`, a user id or the start of a name, as
    `resolve_person` reads them, among everyone the tracker names: the people a task can go
    to AND the teammates who left (their old texts are what a history search is for).
    Anyone else is nobody, in the same words."""
    if isinstance(value, bool) or not isinstance(value, int | str):
        raise bad_request("unknown_assignee", "a person is an @username, a user id or a name")
    people = [*list_assignable_users(conn), *list_unassignable_users(conn)]
    text = str(value).strip()
    if isinstance(value, int) or text.isdigit():
        wanted = int(text)
        if any(person.id == wanted for person in people):
            return wanted
        raise bad_request("unknown_assignee", not_in_team(wanted))
    if text.casefold() == "me":
        return me.id
    folded = text.removeprefix("@").casefold()
    if not folded:
        raise bad_request("unknown_assignee", "a person is an @username, a user id or a name")
    matches = _by_username(people, folded) or _by_name(people, folded)
    if len(matches) == 1:
        return matches[0].id
    if not matches:
        raise bad_request("unknown_assignee", f"{text[:40]!r} matches nobody in the team")
    listed_text = ", ".join(f"{_user_who(p)} ({p.name})" for p in matches[:6])
    raise bad_request("ambiguous_person", f"{text[:40]!r} matches several people: {listed_text}")


def _people(
    conn: sqlite3.Connection, me: User, values: object, also: Sequence[int] = ()
) -> list[int]:
    if values is None:
        return []
    assert isinstance(values, list)  # the schema checked it
    return [resolve_person(conn, me, value, also) for value in values]


def _deadline(value: object) -> object:
    """DD.MM.YYYY -> YYYY-MM-DD; anything else goes to the service's check as it is."""
    if isinstance(value, str):
        match = _DMY.match(value.strip())
        if match:
            day, month, year = match.groups()
            return f"{year}-{int(month):02d}-{int(day):02d}"
    return value


def _mentioned(item: Mapping[str, Any]) -> list[str | None]:
    """The people a text's `@username` handles name (TT-35), as `@username`."""
    return [_who(person) for person in item.get("mentions") or []]


def _cut(text: str | None, limit: int) -> str | None:
    if text is None or len(text) <= limit:
        return text
    return text[:limit].rstrip() + " [...]"


def row(
    task: Mapping[str, Any],
    today: str | None = None,
    *,
    parent_title: bool = False,
    blocks: Sequence[int] = (),
) -> dict[str, Any]:
    """A task as one compact list row (TT-77, one fixed shape): a key is left out when it
    is empty, zero or false. `overdue`: open and due before the team's day in Kyiv
    (`today`, `YYYY-MM-DD`; None: the day now, the load's rule); `blocked`: one of the
    tasks it waits for is open; `blocked_by` the ids it waits for, `blocks` the open tasks
    that wait for it (TT-80, the caller's `load_blocks`); `subtasks` `{done,
    total}`; `links` the link index's URLs of the task and its comments; `description_chars`
    the description's length. `parent_title` (a subtask's) only when the page asks for it:
    the parent is not on the page (`_page`)."""
    out: dict[str, Any] = {
        "id": task["id"],
        "board": task["board"],
        "title": task["title"],
        "status": task["status"],
        "assignees": [_who(person) for person in task["assignees"]],
        "creator": _who(task["creator"]),
    }
    if task["deadline"]:
        out["deadline"] = task["deadline"]
        day = today if today is not None else clock.team_today().isoformat()
        if task["closed_at"] is None and is_late(task["deadline"], day):
            out["overdue"] = True
    if task.get("blocked"):  # TT-77: it waits for an open task (get_task names them)
        out["blocked"] = True
    if task.get("blocked_by"):
        out["blocked_by"] = list(task["blocked_by"])
    if blocks:
        out["blocks"] = list(blocks)
    if task["label"]:
        out["label"] = task["label"]
    if task["parent_id"] is not None:
        out["parent_id"] = task["parent_id"]
        if parent_title and task.get("parent_title"):
            out["parent_title"] = task["parent_title"]
    if task["subtasks_total"]:
        out["subtasks"] = {"done": task["subtasks_done"], "total": task["subtasks_total"]}
    if task["comments_count"]:
        out["comments"] = task["comments_count"]
    if task.get("attachments_count"):
        out["files"] = task["attachments_count"]  # TT-20a
    if task.get("links_count"):
        out["links"] = task["links_count"]
    if task["description"]:
        out["description_chars"] = len(task["description"])
    out["created_at"] = task["created_at"]
    out["updated_at"] = task["updated_at"]
    if task["closed_at"]:
        out["closed_at"] = task["closed_at"]
    out["revision"] = task["revision"]
    return out


def detail(
    task: Mapping[str, Any],
    link: str,
    cut: int | None = DESCRIPTION_MAX,
    today: str | None = None,
    *,
    blocks: Sequence[int] = (),
) -> dict[str, Any]:
    """A row (with `blocks`, the row's) plus the description (cut at `cut` characters,
    `description_truncated`; None: whole), the people it names (TT-80: left out when none,
    as a write's answer does) and the link."""
    out = row(task, today, blocks=blocks)
    description = task["description"]
    if cut is not None and description is not None and len(description) > cut:
        out["description"] = _cut(description, cut)
        out["description_truncated"] = True
    else:
        out["description"] = description
    if task.get("mentions"):
        out["mentions"] = _mentioned(task)
    out["url"] = link
    return out


def _brief(task: Mapping[str, Any]) -> dict[str, Any]:
    return {"id": task["id"], "title": task["title"], "status": task["status"]}


def _member(task: Mapping[str, Any], today: str | None = None) -> dict[str, Any]:
    """TT-80: one of get_task's family (the parent, a sibling, a subtask): the brief, its
    people and its deadline; with `today` (a parent's subtasks) `overdue` as the row says it."""
    out = {**_brief(task), "assignees": [_who(person) for person in task["assignees"]]}
    if task["deadline"]:
        out["deadline"] = task["deadline"]
        if today is not None and task["closed_at"] is None and is_late(task["deadline"], today):
            out["overdue"] = True
    return out


def _links(texts: Sequence[str | None]) -> list[str]:
    """The URLs the texts hold, first seen first: the link index's extractor (TT-21,
    app/links.py), a bare host with `https://` in front, file names left out."""
    found: list[str] = []
    for text in texts:
        for kind, value in extract_links(text):
            link = url_of(value)
            if kind == "link" and link not in found:
                found.append(link)
    return found[:LINKS_MAX]


# --- the handlers --------------------------------------------------------------------

Args = dict[str, Any]


def _get_contract(env: ToolEnv, conn: sqlite3.Connection, _args: Args) -> dict[str, Any]:
    return build_contract(conn, env.user, env.settings, env.kit)


def _since_arg(args: Args, name: str) -> str | None:
    """A `*_since` argument (TT-77): a Kyiv day, also DD.MM.YYYY, as the UTC instant it
    starts; a bad day is `bad_range`."""
    day = _day_arg(args.get(name))
    return since_bound(name, day) if day is not None else None


@dataclass
class _PageRoom:
    """The page stop of list_tasks and search_tasks: an entry costs its compact JSON and a
    separator; one that would pass SEARCH_ROOM ends the page, but the first always goes."""

    used: int = 0

    def takes(self, entry: Mapping[str, Any]) -> bool:
        cost = len(_compact(entry)) + 1
        if self.used and self.used + cost > SEARCH_ROOM:
            return False
        self.used += cost
        return True


def _paged(out: dict[str, Any], offset: int, shown: int, total: int) -> dict[str, Any]:
    """The answer with `next_offset`, the first entry left out, when the page stopped short."""
    if offset + shown < total:
        out["next_offset"] = offset + shown
    return out


def _page(
    conn: sqlite3.Connection,
    tasks: Sequence[Mapping[str, Any]],
    today: str,
    offset: int,
    limit: int,
    extra: Callable[[Mapping[str, Any]], Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """TT-77: a list_tasks page: `{total, today, tasks, next_offset?}`, the rows from
    `offset` while `limit` allows and they fit the room (the page stops before the budget,
    as search_tasks does; `next_offset` names the first row left out). A subtask carries
    `parent_title` unless its parent is on the page; `blocks` comes from one query for the
    page (TT-80). `extra`: the keys an `ids` row adds."""
    window = tasks[offset : offset + limit]
    waiting = load_blocks(conn, [int(task["id"]) for task in window])
    rows: list[dict[str, Any]] = []
    on_page: set[int] = set()
    room = _PageRoom()
    for task in window:
        item = row(
            task,
            today,
            parent_title=task["parent_id"] not in on_page,
            blocks=waiting[int(task["id"])],
        )
        if extra is not None:
            item.update(extra(task))
        if not room.takes(item):
            break
        rows.append(item)
        on_page.add(int(task["id"]))
    for item in rows:  # a parent further down the same page names itself
        if item.get("parent_id") in on_page:
            item.pop("parent_title", None)
    out: dict[str, Any] = {"total": len(tasks), "today": today, "tasks": rows}
    return _paged(out, offset, len(rows), len(tasks))


_WITH_IDS = ("ids", "limit", "offset")


def _listed_by_id(env: ToolEnv, conn: sqlite3.Connection, args: Args, today: str) -> dict[str, Any]:
    """TT-77, the batch read: exactly the named tasks, any status, either level, in the
    order given, each row with its description (cut as get_task cuts a parent's) and url;
    the ids that name no task in `missing`. No filter beside it."""
    others = [name for name in args if name not in _WITH_IDS]
    if others:
        raise bad_request(
            "bad_request",
            f"ids lists exactly those tasks, any status or level: send no {others[0]}",
        )
    wanted = [row_id(task_id, "ids") for task_id in args["ids"]]
    tasks = tasks_by_id(conn, wanted, env.seen(conn))

    def described(task: Mapping[str, Any]) -> dict[str, Any]:
        extra: dict[str, Any] = {}
        text = task["description"]
        if text:
            extra["description"] = _cut(text, PARENT_DESCRIPTION_MAX)
            if len(text) > PARENT_DESCRIPTION_MAX:
                extra["description_truncated"] = True
        extra["url"] = env.link(int(task["id"]))
        return extra

    limit = int(args.get("limit", IDS_MAX))
    out = _page(conn, tasks, today, int(args.get("offset", 0)), limit, described)
    found = {int(task["id"]) for task in tasks}
    missing = [task_id for task_id in dict.fromkeys(wanted) if task_id not in found]
    if missing:
        out["missing"] = missing
    return out


def _list_tasks(env: ToolEnv, conn: sqlite3.Connection, args: Args) -> dict[str, Any]:
    today = clock.team_today().isoformat()
    if "ids" in args:
        return _listed_by_id(env, conn, args, today)
    board = args.get("board")
    board_id = board_id_for(conn, board, env.seen(conn)) if board is not None else None
    assignee_id = env.user.id if args.get("mine") else None
    if args.get("assignee") is not None:
        who = resolve_person(conn, env.user, args["assignee"])
        if assignee_id is not None and who != assignee_id:
            raise bad_request("bad_request", "mine and assignee name two people: send one")
        assignee_id = who
    status = args.get("status")
    tasks = list_tasks(
        conn,
        board_id=board_id,
        status=parse_status(conn, status) if status is not None else None,
        assignee_id=assignee_id,
        creator_id=env.user.id if args.get("asked_by_me") else None,
        label=args.get("label") or None,
        q=args.get("q") or None,
        include_done=bool(args.get("include_done")),
        only_done=bool(args.get("only_done")),
        include_subtasks=bool(args.get("include_subtasks")),
        overdue_before=today if args.get("overdue") else None,
        created_since=_since_arg(args, "created_since"),
        updated_since=_since_arg(args, "updated_since"),
        closed_since=_since_arg(args, "closed_since"),
        blocked=args.get("blocked"),
        seen=env.seen(conn),
    )
    limit = int(args.get("limit", DEFAULT_LIMIT))
    return _page(conn, tasks, today, int(args.get("offset", 0)), limit)


# TT-68 (item 9): a task as a person pastes it, wherever a tool takes one (`task_id`, and
# create_task's `parent_id`): the id, `#19`, `?task=19`, or the dashboard's link
# `https://.../?board=general&task=19` (the id of `task=`, any order of the query, a `#`
# fragment ignored). The schema lets a string through; this reads it.
TASK_REF_SHAPES = "a task id (19), #19, ?task=19 or the task's link (.../?task=19)"
TASK_REF_MAX = 2048  # characters of a pasted link
_TASK_DIGITS = re.compile(r"#?([0-9]{1,19})")


def task_ref(value: object, name: str) -> int:
    """The task id a reference names, else 400 `bad_request` naming the shapes."""
    number = 0
    if isinstance(value, int) and not isinstance(value, bool):
        number = value
    elif isinstance(value, str) and len(value) <= TASK_REF_MAX:
        text = value.strip()
        digits: str | None = None
        found = _TASK_DIGITS.fullmatch(text)
        if found is not None:
            digits = found.group(1)
        elif "?" in text:
            query = text.split("?", 1)[1].split("#", 1)[0]
            values = parse_qs(query, keep_blank_values=True).get("task", [])
            if len(values) == 1 and re.fullmatch(r"[0-9]{1,19}", values[0]):
                digits = values[0]
        number = int(digits) if digits is not None else 0
    if not 0 < number <= MAX_ROW_ID:
        raise bad_request("bad_request", f"{name}: {TASK_REF_SHAPES}")
    return number


def row_id(value: object, name: str) -> int:
    """An id argument (the schema made it an integer, TT-80: no bounds in tools/list) as
    SQLite holds one, 1 to MAX_ROW_ID, else 400 `bad_request` naming the argument."""
    if not is_row_id(value):
        raise bad_request("bad_request", f"{name}: {value!r} is not an id (1 to {MAX_ROW_ID})")
    return value


def count_arg(value: object, name: str, low: int, high: int) -> int:
    """A count argument (`history`, `weeks`; the schema says integer, the description the
    bounds), `low` to `high`, else 400 `bad_request` naming the argument, as `row_id`."""
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise bad_request("bad_request", f"{name}: {value!r} is not a whole number {low} to {high}")
    return value


def _get_task(env: ToolEnv, conn: sqlite3.Connection, args: Args) -> dict[str, Any]:
    task_id = task_ref(args["task_id"], "task_id")
    history = count_arg(args.get("history", 0), "history", 0, HISTORY_MAX)
    full = bool(args.get("full"))
    task = task_json(conn, require_task(conn, task_id, env.seen(conn)))
    out = detail(task, env.link(task_id), None if full else DESCRIPTION_CUT)
    # TT-75: the task this one repeats and its next repeat, each only while it exists
    out.update((key, ref) for key, ref in repeat_refs(conn, task_id).items() if ref is not None)
    # TT-77: what it waits for and what waits for it, each only when there is one
    for key, briefs in (
        ("blocked_by", blocked_by_briefs(conn, task_id)),
        ("blocks", blocks_briefs(conn, task_id)),
    ):
        if briefs:
            out[key] = briefs
    texts: list[str | None] = [task["description"]]
    if task["parent_id"] is None:
        subtasks = list_subtasks(conn, task_id)
        if subtasks:
            today = clock.team_today().isoformat()
            out["subtasks"] = [_member(sub, today) for sub in subtasks]
    else:
        # TT-77: the parent is named, its text and its URLs only on request; TT-80: the
        # family's people and deadlines
        parent = task_json(conn, require_task(conn, int(task["parent_id"]), env.seen(conn)))
        block: dict[str, Any] = {**_member(parent), "url": env.link(int(parent["id"]))}
        if parent["description"]:
            block["description_chars"] = len(parent["description"])
        if full or args.get("with_parent_description"):
            text = parent["description"]
            block["description"] = text if full else _cut(text, PARENT_DESCRIPTION_MAX)
            texts.append(text)
        out["parent"] = block
        out["siblings"] = [
            _member(sub) for sub in list_subtasks(conn, parent["id"]) if sub["id"] != task_id
        ]
    comments = list_comments(conn, task_id)
    out["comments_total"] = len(comments)
    # TT-86c: `comments_before` (a comment id) pages back: only the older ones count below.
    before = args.get("comments_before")
    page = comments if before is None else [c for c in comments if c["id"] < before]
    # The newest N; `full` alone shows every one, an explicit comments_limit still counts.
    if full and "comments_limit" not in args:
        shown = page
    else:
        limit = int(args.get("comments_limit", COMMENTS_DEFAULT))
        shown = page[max(len(page) - limit, 0) :]
    out["comments"] = [
        {
            "id": comment["id"],
            "author": _who(comment["author"]),
            "at": comment["created_at"],
            "body": comment["body"],
            **({"mentions": _mentioned(comment)} if comment.get("mentions") else {}),
        }
        for comment in shown
    ]
    texts.extend(comment["body"] for comment in comments)
    links = _links(texts)
    if links:  # TT-80: none, no key (as the row's count); `files` stays, TT-20a's
        out["links"] = links
    # TT-20a: every file of the task, its comments' too (none hidden by the comments' cut)
    out["files"] = [_file(env, item) for item in task_files(conn, task_id)]
    if history:  # TT-80: only on request (no key without it)
        changes = _history(conn, task_id, history)
        if changes:
            out["history"] = changes
    return out


def _file(env: ToolEnv, item: Mapping[str, Any]) -> dict[str, Any]:
    """A file as get_task lists it: the absolute url, the comment it came with."""
    out: dict[str, Any] = {
        "id": item["id"],
        "name": item["filename"],
        "mime": item["mime"],
        "size": item["size"],
        "url": env.settings.public_url.rstrip("/") + item["url"],
    }
    if item["comment_id"] is not None:
        out["comment_id"] = item["comment_id"]
    return out


# --- get_task's history (TT-80) --------------------------------------------------------

# A comment's events are get_task's `comments`: not in the history.
_NOT_HISTORY = frozenset({"comment_added", "mentioned"})
# The fields an `updated` event carries `{from, to}` for (app/tasks.py `_write_changes`); a
# description is "rewritten" (its text is the task's).
_FIELD_CHANGES = ("title", "deadline", "label", "parent_id", "blocked_by")
_ELLIPSIS = "…"
_KEEP = 12  # the first cut of a text keeps at least this many characters
# `_fit_entry`'s last pass, the least informative first: a value that still does not fit is
# `…`, its key kept (an entry always names what changed).
_DROPPED_FIRST = (
    "description",
    "label",
    "title",
    "files",
    "blocked_by",
    "repeated",
    "assignees",
    "status",
    "deadline",
)


def _change(event: Mapping[str, Any], who: Callable[[int], str]) -> dict[str, Any] | None:
    """One event of `list_events` as a history entry, `{at, by, ...}` with what changed
    (`by` left out when no person did it), else None."""
    kind, payload = event["type"], event["payload"]
    entry: dict[str, Any] = {"at": event["created_at"]}
    if event["actor"] is not None:
        entry["by"] = who(int(event["actor"]["id"]))
    if kind == "created":
        entry["created"] = True
    elif kind == "status_changed":
        entry["status"] = [payload.get("from"), payload.get("to")]
    elif kind == "assigned":
        sides = {
            side: [who(int(i)) for i in payload.get(side) or []] for side in ("added", "removed")
        }
        entry["assignees"] = {side: names for side, names in sides.items() if names}
    elif kind == "updated":
        changes = payload.get("changes") or {}
        for name in payload.get("fields") or []:
            if name == "description":
                entry["description"] = "rewritten"
            elif name in _FIELD_CHANGES and isinstance(changes.get(name), dict):
                entry[name] = [changes[name].get("from"), changes[name].get("to")]
    elif kind == "attachment_added":
        entry["files"] = {"added": list(payload.get("names") or [])}
    elif kind == "attachment_removed":
        entry["files"] = {"removed": [payload.get("filename")]}
    elif kind == "repeated":
        entry["repeated"] = {"from": payload.get("from_id"), "to": payload.get("to_id")}
    return entry if set(entry) - {"at", "by"} else None


def _texts(value: dict[str, Any] | list[Any]) -> list[tuple[Any, Any]]:
    """(holder, key) of every string inside a change's value."""
    found: list[tuple[Any, Any]] = []
    for key, item in value.items() if isinstance(value, dict) else enumerate(value):
        if isinstance(item, str):
            found.append((value, key))
        elif isinstance(item, (dict, list)):
            found.extend(_texts(item))
    return found


def _fits(entry: Mapping[str, Any]) -> bool:
    return len(_compact(entry)) <= HISTORY_ENTRY_MAX


def _leaves(entry: Mapping[str, Any], hidden: Mapping[int, int]) -> list[tuple[Any, Any, str]]:
    """(holder, key, text) of every text a cut may shorten: inside the change's values (a
    title's or a label's old and new, statuses, file names), never `at`, `by`, a deadline, a
    person or a list's "+N more"."""
    found: list[tuple[Any, Any, str]] = []
    for name, value in entry.items():
        if name in ("at", "by", "assignees", "deadline") or not isinstance(value, (dict, list)):
            continue
        for holder, key in _texts(value):
            marker = isinstance(holder, list) and id(holder) in hidden and key == len(holder) - 1
            if not marker:
                found.append((holder, key, holder[key]))
    return found


def _cut_texts(
    entry: dict[str, Any], leaves: list[tuple[Any, Any, str]], low: int, high: int
) -> bool:
    """The texts cut to one length with an ellipsis, the longest from `low` to `high` that
    fits; False (the texts left at `low`) when none does."""

    def cap(length: int) -> None:
        for holder, key, text in leaves:
            short = text[: length - 1].rstrip() + _ELLIPSIS
            holder[key] = text if len(text) <= length else short

    cap(low)
    if not _fits(entry):
        return False
    while low < high:  # `low` always fits
        middle = (low + high + 1) // 2
        cap(middle)
        low, high = (middle, high) if _fits(entry) else (low, middle - 1)
    cap(low)
    return True


def _lists(entry: Mapping[str, Any]) -> list[list[Any]]:
    """The lists a cut may shorten: each side of the people, of the files, of blocked_by."""
    found: list[list[Any]] = []
    for key in ("assignees", "files", "blocked_by"):
        value = entry.get(key)
        sides = value.values() if isinstance(value, dict) else value
        if isinstance(sides, Collection) and not isinstance(sides, str):
            found.extend(side for side in sides if isinstance(side, list))
    return found


def _more(entry: dict[str, Any], lists: list[list[Any]], hidden: dict[int, int], keep: int) -> None:
    """The longest list keeps its first items and "+N more" (`hidden` counts what each one
    hides), an item at a time, until the entry fits or every list holds `keep` items; a list
    that "+N more" would not make shorter (two ids) is left whole."""

    def shrinks(items: list[Any]) -> bool:
        shown = len(items) - (1 if id(items) in hidden else 0)
        least = [*items[:keep], f"+{hidden.get(id(items), 0) + shown - keep} more"]
        now = json.dumps(items, ensure_ascii=False)
        return shown > keep and len(json.dumps(least, ensure_ascii=False)) < len(now)

    while not _fits(entry):
        longer = [items for items in lists if shrinks(items)]
        if not longer:
            return
        items = max(longer, key=len)
        if id(items) in hidden:
            items.pop()  # the "+N more"
        items.pop()
        hidden[id(items)] = hidden.get(id(items), 0) + 1
        items.append(f"+{hidden[id(items)]} more")


def _fit_entry(entry: dict[str, Any]) -> dict[str, Any]:
    """An entry inside HISTORY_ENTRY_MAX characters of compact JSON, every key kept, in
    passes until it fits: the texts cut to one length (`_cut_texts`), the longest down to
    _KEEP; the lists (people, files, blocked_by ids) their first item and "+N more"; the
    texts down to one character; the lists "+N more" alone; the values `…` in
    _DROPPED_FIRST's order. The last pass always fits: `at`, a name and five keys of `…`
    are under 160 characters."""
    if _fits(entry):
        return entry
    hidden: dict[int, int] = {}
    leaves = _leaves(entry, hidden)
    if _cut_texts(entry, leaves, _KEEP, max((len(text) for *_, text in leaves), default=0)):
        return entry
    lists = _lists(entry)
    _more(entry, lists, hidden, 1)
    if _fits(entry) or _cut_texts(entry, _leaves(entry, hidden), 1, _KEEP):
        return entry
    _more(entry, lists, hidden, 0)
    for key in _DROPPED_FIRST:
        if _fits(entry):
            break
        if key in entry:
            entry[key] = _ELLIPSIS
    return entry


def _history(conn: sqlite3.Connection, task_id: int, limit: int) -> list[dict[str, Any]]:
    """The task's newest `limit` changes, newest first: what `GET /api/tasks/{id}/events`
    answers without the comments' events, each entry `_change` inside `_fit_entry`."""
    names: dict[int, str] = {}

    def who(user_id: int) -> str:
        if user_id not in names:
            user = get_user(conn, user_id)
            names[user_id] = _user_who(user) if user is not None else f"#{user_id}"
        return names[user_id]

    entries: list[dict[str, Any]] = []
    for event in reversed(list_events(conn, task_id)):
        if len(entries) == limit:
            break
        entry = None if event["type"] in _NOT_HISTORY else _change(event, who)
        if entry is not None:
            entries.append(_fit_entry(entry))
    return entries


def _day_arg(value: object) -> str | None:
    """A day argument of get_load: DD.MM.YYYY -> YYYY-MM-DD, else as sent (the schema
    made it a string); the period's own check refuses a bad one (`bad_range`)."""
    day = _deadline(value)
    return day if isinstance(day, str) else None


_LOAD_COUNTS = ("open", "done", "overdue", "earlier", "no_deadline")


def _lean(item: Mapping[str, Any]) -> dict[str, Any]:
    """A load entry's own keys without the empty ones (a zero, null, false, an empty list)."""
    return {key: value for key, value in item.items() if value not in (0, None, False, [])}


def _load_person(person: Mapping[str, Any], lists: bool) -> dict[str, Any]:
    """TT-80: a person of GET /api/load as get_load answers it: `username` as `@x`, no
    `has_avatar`, zero counts left out, a board row only when one of its counts is not
    zero; the task lists (their empty keys left out) only with `lists`."""
    out: dict[str, Any] = {"id": person["id"], "name": person["name"]}
    if person["username"]:
        out["username"] = f"@{person['username']}"
    out.update(_lean({key: person[key] for key in _LOAD_COUNTS if key in person}))
    boards = [_lean(board) for board in person["boards"]]
    boards = [board for board in boards if len(board) > 1]  # more than its slug
    if boards:
        out["boards"] = boards
    if lists:
        for key in TASK_LISTS:
            if person.get(key):
                out[key] = [_lean(task) for task in person[key]]
    return out


def _get_load(env: ToolEnv, conn: sqlite3.Connection, args: Args) -> dict[str, Any]:
    """TT-57, TT-64: the team's load, the numbers of GET /api/load for the same period
    (`week`: any day of the week wanted; `from` / `to`; `all`: TT-57's timeless one; the
    current week by default). TT-80: lean (`_load_person`); with `user` that person alone,
    with their task lists; `weeks`: a series (`_load_weeks`)."""
    today = clock.team_today()
    if "weeks" in args:
        return _load_weeks(env, conn, args, today)
    period = load_period(
        today,
        start=_day_arg(args.get("from")),
        end=_day_arg(args.get("to")),
        week=_day_arg(args.get("week")),
        every=bool(args.get("all")),
    )
    load = team_load(conn, today, period, env.seen(conn))
    wanted = _wanted(env, conn, args)
    load["people"] = _lean_people(load["people"], wanted, lists=wanted is not None)
    return load


def _wanted(env: ToolEnv, conn: sqlite3.Connection, args: Args) -> int | None:
    """get_load's `user`, resolved; None: everyone."""
    return resolve_person(conn, env.user, args["user"]) if args.get("user") is not None else None


def _lean_people(
    people: list[dict[str, Any]], wanted: int | None, *, lists: bool
) -> list[dict[str, Any]]:
    return [_load_person(p, lists) for p in people if wanted is None or p["id"] == wanted]


def _load_weeks(env: ToolEnv, conn: sqlite3.Connection, args: Args, today: date) -> dict[str, Any]:
    """TT-80: `weeks` whole weeks from the one of `week` (else this week), `{today, weeks:
    [{from, to, people}]}`, each week's numbers as get_load's for that week, lean, never the
    task lists (with `user` too); `from`, `to` or `all` beside it is `bad_range`."""
    count = count_arg(args["weeks"], "weeks", 1, WEEKS_MAX)
    if args.get("all") or any(str(args.get(key) or "").strip() for key in ("from", "to")):
        raise bad_request(
            "bad_range", "weeks counts whole weeks from week (else this week): no from, to or all"
        )
    first = load_period(today, week=_day_arg(args.get("week")))
    assert first is not None  # a week, never `all`
    wanted = _wanted(env, conn, args)
    weeks: list[dict[str, Any]] = []
    for number in range(count):
        step = timedelta(weeks=number)
        load = team_load(conn, today, Period(first.start + step, first.end + step), env.seen(conn))
        people = _lean_people(load["people"], wanted, lists=False)
        weeks.append({"from": load["from"], "to": load["to"], "people": people})
    return {"today": today.isoformat(), "weeks": weeks}


def _found_task(task: Mapping[str, Any]) -> dict[str, Any]:
    """A hit's task, compact: who and where, not its counts."""
    out: dict[str, Any] = {
        "id": task["id"],
        "board": task["board"],
        "title": task["title"],
        "status": task["status"],
        "assignees": [_who(person) for person in task["assignees"]],
        "creator": _who(task["creator"]),
    }
    for key in ("deadline", "label", "parent_id", "closed_at"):
        if task[key] is not None:
            out[key] = task[key]
    return out


def search_hit(
    hit: Mapping[str, Any], link: str, shown: Collection[str] | None = None
) -> dict[str, Any]:
    """A hit of GET /api/search as search_tasks answers it (people as `@username`).
    `shown` (TT-80): the snippets an earlier hit of the same task showed on this page; then
    the task is `{id}` alone, no `url`, and a snippet among them is left out."""
    out: dict[str, Any] = {
        "task": _found_task(hit["task"]) if shown is None else {"id": hit["task"]["id"]},
    }
    if shown is None:
        out["url"] = link
    out["where"] = hit["where"]
    out["at"] = hit["at"]
    out["by"] = _who(hit["author"])
    if hit["comment"] is not None:
        out["comment_id"] = hit["comment"]["id"]
    if shown is None or hit["snippet"] not in shown:
        out["snippet"] = hit["snippet"]
    if hit.get("link") is not None:
        out["link"] = hit["link"]  # a link hit's own
    if hit["links"]:
        out["links"] = hit["links"]
    if hit["file"] is not None:
        out["file"] = hit["file"]["filename"]
        if hit["file"]["id"] is not None:
            out["file_id"] = hit["file"]["id"]  # TT-20a: an attachment (tasks download ID)
    return out


def _search_tasks(env: ToolEnv, conn: sqlite3.Connection, args: Args) -> dict[str, Any]:
    """TT-21: GET /api/search for the same arguments (`since` / `until` also as
    DD.MM.YYYY, `by` also as the start of a name), its hits compact; a page stops before the
    budget, `next_offset` names the first hit left out."""
    params: dict[str, str] = {}
    for key in ("q", "kind", "board"):
        if args.get(key) is not None:
            params[key] = str(args[key])
    if args.get("by") is not None:
        params["by"] = str(resolve_author(conn, env.user, args["by"]))
    for key in ("since", "until"):
        day = _day_arg(args.get(key))
        if day is not None:
            params[key] = day
    if "include_done" in args:
        params["include_done"] = "1" if args["include_done"] else "0"
    limit, offset = int(args.get("limit", SEARCH_DEFAULT)), int(args.get("offset", 0))
    params["limit"], params["offset"] = str(limit), str(offset)
    found = search(conn, parse_search(conn, env.user, params, env.seen(conn)))
    hits = search_page(found.hits, env.link)
    return _paged({"total": found.total, "hits": hits}, offset, len(hits), found.total)


def search_page(
    found: Sequence[Mapping[str, Any]], link: Callable[[int], str]
) -> list[dict[str, Any]]:
    """A search_tasks page: the hits in order while they fit the room (the page stops
    before the budget); TT-80: a task already on the page is not repeated, nor a snippet
    it already showed (`search_hit`'s `shown`)."""
    hits: list[dict[str, Any]] = []
    seen: dict[int, set[str]] = {}
    room = _PageRoom()
    for hit in found:
        task_id = int(hit["task"]["id"])
        compact = search_hit(hit, link(task_id), seen.get(task_id))
        if not room.takes(compact):
            break
        hits.append(compact)
        seen.setdefault(task_id, set()).add(hit["snippet"])
    return hits


def _get_task_links(env: ToolEnv, conn: sqlite3.Connection, args: Args) -> dict[str, Any]:
    """TT-21: GET /api/tasks/{id}/links, compact: `{url}` or `{file}`, where, by, at."""
    task_id = task_ref(args["task_id"], "task_id")
    require_task(conn, task_id, env.seen(conn))
    links: list[dict[str, Any]] = []
    for item in load_links(conn, task_id):
        entry: dict[str, Any] = (
            {"url": item["url"]} if item["kind"] == "link" else {"file": item["filename"]}
        )
        entry["where"] = item["where"]
        if item["comment_id"] is not None:
            entry["comment_id"] = item["comment_id"]
        entry["by"] = _who(item["author"])
        entry["at"] = item["found_at"]
        links.append(entry)
    return {"task_id": task_id, "url": env.link(task_id), "links": links}


_CREATE_KEYS = (
    "board",
    "title",
    "description",
    "status",
    "deadline",
    "label",
    "parent_id",
    "blocked_by",  # TT-77
)
# What a dry-run create's preview leaves out: the rolled-back row's id, stamps and revision.
_NOT_PREVIEWED = ("id", "created_at", "updated_at", "closed_at", "revision")
_UPDATE_KEYS = ("title", "description", "status", "deadline", "label", "parent_id", "blocked_by")


def _create_task(env: ToolEnv, conn: sqlite3.Connection, args: Args) -> dict[str, Any]:
    body: dict[str, Any] = {key: args[key] for key in _CREATE_KEYS if key in args}
    if "parent_id" in body:
        body["parent_id"] = task_ref(body["parent_id"], "parent_id")
    if "deadline" in body:
        body["deadline"] = _deadline(body["deadline"])
    if "assignees" in args:
        body["assignee_ids"] = _people(conn, env.user, args["assignees"])
    if args.get("dry_run"):
        result, notified = _dry_run(
            env.settings, lambda c: create_task(c, env.user, body, bearer=True, seen=env.seen(c))
        )
        task = result.body
        preview = {key: value for key, value in row(task).items() if key not in _NOT_PREVIEWED}
        return {
            "dry_run": True,
            "would_create": {**preview, "description": task["description"]},
            "would_notify": _names(conn, notified),
            "written": False,
        }
    result = create_task(
        conn,
        env.user,
        body,
        idempotency_key=args.get("idempotency_key"),
        dispatcher=env.dispatcher(),
        bearer=True,  # TT-88: the MCP is bearer only (app/mcp/server.py)
        seen=env.seen(conn),
    )
    task = result.body
    task_id = int(task["id"])
    waiting = load_blocks(conn, [task_id])[task_id]  # a replayed answer's task may have some
    out: dict[str, Any] = {
        "created": True,
        "task": {**row(task, blocks=waiting), "url": env.link(task_id)},
    }
    if task.get("mentions"):  # a key stored before TT-35 replays an answer without it
        out["mentions"] = _mentioned(task)
    if result.replayed:
        out["replayed"] = True
    out["notifies"] = _notified(conn, result.event_ids)
    return out


_COMPARED = ("title", "description", "status", "deadline", "label", "parent_id", "blocked_by")


def _changes(before: Mapping[str, Any], after: Mapping[str, Any]) -> dict[str, Any]:
    changed: dict[str, Any] = {}
    for key in _COMPARED:
        if before[key] != after[key]:
            changed[key] = "rewritten" if key == "description" else [before[key], after[key]]
    old = [_who(p) for p in before["assignees"]]
    new = [_who(p) for p in after["assignees"]]
    if set(old) != set(new):
        changed["assignees"] = [old, new]
    return changed


_NOTHING_TO_CHANGE = (
    "nothing to change: send at least one of title, description, status, assignees, "
    "deadline, label, parent_id, blocked_by"
)


def _update_body(env: ToolEnv, conn: sqlite3.Connection, task_id: int, args: Args) -> Args:
    """update_task's arguments as the service's PATCH body: the people resolved (the task's
    own count although not assignable), the deadline read, the revision checked."""
    body: dict[str, Any] = {key: args[key] for key in _UPDATE_KEYS if key in args}
    if "deadline" in body:
        body["deadline"] = _deadline(body["deadline"])
    if body.get("parent_id") is not None:  # the new parent as a person pastes it; null: none
        body["parent_id"] = task_ref(body["parent_id"], "parent_id")
    if "assignees" in args:
        current = task_assignee_ids(conn, task_id)
        body["assignee_ids"] = _people(conn, env.user, args["assignees"], also=current)
    if not body:
        raise bad_request("bad_request", _NOTHING_TO_CHANGE)
    body["revision"] = row_id(args["revision"], "revision")
    return body


def _would(
    env: ToolEnv, conn: sqlite3.Connection, task_id: int, before: Mapping[str, Any], body: Args
) -> dict[str, Any]:
    """A dry run of one edit: what it would change and who would hear, nothing written."""
    result, notified = _dry_run(
        env.settings, lambda c: update_task(c, env.user, task_id, body, seen=env.seen(c))
    )
    return {"would_change": _changes(before, result.body), "would_notify": _names(conn, notified)}


def _update_task(env: ToolEnv, conn: sqlite3.Connection, args: Args) -> dict[str, Any]:
    task_id = task_ref(args["task_id"], "task_id")
    before = task_json(conn, require_task(conn, task_id, env.seen(conn)))
    body = _update_body(env, conn, task_id, args)
    if args.get("dry_run"):
        would = _would(env, conn, task_id, before, body)
        return {"dry_run": True, "task_id": task_id, **would, "written": False}
    result = update_task(
        conn, env.user, task_id, body, dispatcher=env.dispatcher(), seen=env.seen(conn)
    )
    after = result.body
    changed = _changes(before, after)
    waiting = load_blocks(conn, [task_id])[task_id]
    out: dict[str, Any] = {
        "task": {**row(after, blocks=waiting), "url": env.link(task_id)},
        "changed": changed,
    }
    if "description" in changed and after["mentions"]:
        out["mentions"] = _mentioned(after)
    if not changed:
        out["no_op"] = True
    out["notifies"] = _notified(conn, result.event_ids)
    return out


# --- update_tasks (TT-79b) -------------------------------------------------------------


def _items(args: Args) -> list[tuple[int, Args]]:
    """update_tasks' items, checked whole before any write: 1 to UPDATES_MAX objects of
    update_task's arguments (dry_run aside), each with a field to change, each task once;
    `(task id, item)` in order, else 400 naming the item (`items[2]`)."""
    items: list[object] = args["items"]
    if not 0 < len(items) <= UPDATES_MAX:
        raise bad_request(
            "bad_request", f"items: 1 to {UPDATES_MAX} tasks in one call, not {len(items)}"
        )
    checked: list[tuple[int, Args]] = []
    seen: dict[int, int] = {}
    for index, value in enumerate(items):
        where = f"items[{index}]"
        item = checked_object(_ITEM_SCHEMA, value, where)
        task_id = task_ref(item["task_id"], f"{where}.task_id")
        row_id(item["revision"], f"{where}.revision")
        if not any(key in item for key in (*_UPDATE_KEYS, "assignees")):
            raise bad_request("bad_request", f"{where}: {_NOTHING_TO_CHANGE}")
        if task_id in seen:
            raise bad_request(
                "bad_request",
                f"{where}: task #{task_id} is items[{seen[task_id]}] too: each task once",
            )
        seen[task_id] = index
        checked.append((task_id, item))
    return checked


def _item_error(conn: sqlite3.Connection, task_id: int, error: ApiError) -> dict[str, Any]:
    """An item the service refused: its code and message; `stale` instead of the message
    the task as it is now, a row (its revision says what the message would: never the
    description, the answer holds 50 of them)."""
    out: dict[str, Any] = {"task_id": task_id, "ok": False, "code": error.code}
    task = (error.extra or {}).get("task")
    if isinstance(task, dict):
        out["task"] = row(task, blocks=load_blocks(conn, [task_id])[task_id])
    else:
        out["message"] = error.message
    return out


def _update_item(
    env: ToolEnv, conn: sqlite3.Connection, task_id: int, item: Args, dry_run: bool
) -> dict[str, Any]:
    """One item: update_task's path, its own transaction (TT-42), its own result: `ok` with
    the new revision, what changed, the url and who hears; a dry run's would_change and
    would_notify; a refusal (`_item_error`)."""
    try:
        before = task_json(conn, require_task(conn, task_id, env.seen(conn)))
        body = _update_body(env, conn, task_id, item)
        if dry_run:
            return {"task_id": task_id, "ok": True, **_would(env, conn, task_id, before, body)}
        result = update_task(
            conn, env.user, task_id, body, dispatcher=env.dispatcher(), seen=env.seen(conn)
        )
    except ApiError as error:
        return _item_error(conn, task_id, error)
    after = result.body
    changed = _changes(before, after)
    out: dict[str, Any] = {"task_id": task_id, "ok": True, "revision": after["revision"]}
    out["changed"] = changed
    if "description" in changed and after["mentions"]:
        out["mentions"] = _mentioned(after)
    if not changed:
        out["no_op"] = True
    out["url"] = env.link(task_id)
    out["notifies"] = _notified(conn, result.event_ids)
    return out


def _bare(item: Mapping[str, Any]) -> dict[str, Any]:
    """An item's result at its shortest: the task, ok, the new revision or the code (a
    stale one: the task's revision now), no_op."""
    out: dict[str, Any] = {key: item[key] for key in ("task_id", "ok", "revision") if key in item}
    if "code" in item:
        out["code"] = item["code"]
        if isinstance(item.get("task"), dict):
            out["revision"] = item["task"]["revision"]
    for key in ("no_op", "result_unknown"):
        if item.get(key):
            out[key] = True
    return out


def _fit(results: list[dict[str, Any]]) -> bool:
    """The results inside the answer's room, the writes being done (run_tool's budget check
    comes after them: an over_budget there would hide what was written): the largest
    results cut to `_bare` first, until they fit. True when one was cut."""
    sizes = [len(_compact(item)) + 1 for item in results]
    cut = False
    for index in sorted(range(len(results)), key=lambda i: -sizes[i]):
        if sum(sizes) <= SEARCH_ROOM:
            break
        results[index] = _bare(results[index])
        sizes[index] = len(_compact(results[index])) + 1
        cut = True
    return cut


def _update_tasks(env: ToolEnv, conn: sqlite3.Connection, args: Args) -> dict[str, Any]:
    """TT-79b: update_task for each item, in order, in one call: each item its own write and
    result, one refused never undoing another (a stale one names the task now); a shape
    error refuses the whole list before any write (`_items`). The person's minute folds the
    batch into one message per teammate as it folds single calls."""
    items = _items(args)
    dry_run = bool(args.get("dry_run"))
    results: list[dict[str, Any]] = []
    for task_id, item in items:
        try:
            results.append(_update_item(env, conn, task_id, item, dry_run))
        except Exception:
            log.exception("mcp: update_tasks item task #%d failed", task_id)
            results.append(
                {
                    "task_id": task_id,
                    "ok": False,
                    "code": "internal_error",
                    "message": "internal server error; the details are logged",
                    "result_unknown": not dry_run,
                }
            )
    out: dict[str, Any] = {"dry_run": True} if dry_run else {}
    if not dry_run:
        stale = sum(1 for item in results if item.get("code") == "stale")
        applied = sum(1 for item in results if item["ok"])
        out.update(applied=applied, stale=stale, failed=len(results) - applied - stale)
    out["results"] = results
    if _fit(results):
        out["shortened"] = True
    if dry_run:
        out["written"] = False
    return out


def _add_comment(env: ToolEnv, conn: sqlite3.Connection, args: Args) -> dict[str, Any]:
    task_id = task_ref(args["task_id"], "task_id")
    result = add_comment(
        conn,
        env.user,
        task_id,
        {"body": args["body"]},
        idempotency_key=args.get("idempotency_key"),
        dispatcher=env.dispatcher(),
        seen=env.seen(conn),
    )
    out: dict[str, Any] = {
        "comment_id": result.body["id"],
        "task_id": task_id,
        "url": env.link(task_id),
    }
    if result.body.get("mentions"):
        out["mentions"] = _mentioned(result.body)
    if result.replayed:
        out["replayed"] = True
    out["notifies"] = _notified(conn, result.event_ids)
    return out


def _attach_file(env: ToolEnv, conn: sqlite3.Connection, args: Args) -> dict[str, Any]:
    """One file from base64 down the multipart path (app/attachments.py: `FileBatch`, then
    `add_task_files`): the same type, cap, store, event and notification as the API's."""
    task_id = task_ref(args["task_id"], "task_id")
    comment_id = row_id(args["comment_id"], "comment_id") if "comment_id" in args else None
    seen = env.seen(conn)
    require_task(conn, task_id, seen)  # the 404 before the bytes, as the API's
    batch = FileBatch(env.settings)
    try:
        files = batch.take([decode_base64(args["filename"], args["content_base64"])])
        result = add_task_files(
            conn,
            env.settings,
            env.user,
            task_id,
            files,
            idempotency_key=args.get("idempotency_key"),
            dispatcher=env.dispatcher(),
            seen=seen,
            comment_id=comment_id,
        )
    finally:
        batch.cleanup()
    item = result.body["attachments"][0]
    out: dict[str, Any] = {**_file(env, item), "task_id": task_id}
    if item.get("existing"):
        out["existing"] = True
    if result.replayed:
        out["replayed"] = True
    out["notifies"] = _notified(conn, result.event_ids)
    return out


def _create_board(env: ToolEnv, conn: sqlite3.Connection, args: Args) -> dict[str, Any]:
    """TT-106: an admin's key makes a public board, as `POST /api/boards` with a token: the
    name check sees the public boards only, so no answer tells of a private one."""
    if not env.user.is_admin:
        raise ApiError(403, "forbidden", "admin role required")
    board = create_board(conn, env.user, args["name"], env.seen(conn))
    url = f"{env.settings.public_url}/?board={board['slug']}"
    return {"created": True, "board": {**board, "url": url}}


def _level_of(conn: sqlite3.Connection, task_id: int, seen: Seen) -> tuple[int, int | None]:
    found = conn.execute(
        "SELECT board_id, parent_id FROM tasks WHERE id = ?", (task_id,)
    ).fetchone()
    if found is None or int(found["board_id"]) not in seen:  # TT-93: as a missing one
        raise ApiError(404, "not_found", f"task #{task_id} not found")
    return int(found["board_id"]), found["parent_id"]


def _move_task(env: ToolEnv, conn: sqlite3.Connection, args: Args) -> dict[str, Any]:
    task_id = task_ref(args["task_id"], "task_id")
    has_after, to = "after" in args, args.get("to")
    if has_after == (to is not None):
        raise bad_request("bad_request", 'send one of after (a task id) or to ("top" / "bottom")')
    after_id = row_id(args["after"], "after") if has_after else None
    board_id, parent_id = _level_of(conn, task_id, env.seen(conn))
    if has_after:
        after: int | None = after_id
    elif to == "top":
        after = None
    else:
        others = [other for other in level_ids(conn, board_id, parent_id) if other != task_id]
        if not others:
            return {"task_id": task_id, "order": [task_id], "moved": False}
        after = others[-1]
    before = level_ids(conn, board_id, parent_id)
    update_task(
        conn, env.user, task_id, {"after": after}, dispatcher=env.dispatcher(), seen=env.seen(conn)
    )
    order = level_ids(conn, board_id, parent_id)
    return {"task_id": task_id, "order": order, "moved": order != before}


def _reorder_tasks(env: ToolEnv, conn: sqlite3.Connection, args: Args) -> dict[str, Any]:
    board, parent_id = args.get("board"), args.get("parent_id")
    if (board is None) == (parent_id is None):
        raise bad_request(
            "bad_request", "send one of board (the top-level tasks) or parent_id (its subtasks)"
        )
    body = {"ids": [row_id(task_id, "task_ids") for task_id in args["task_ids"]]}
    if board is not None:
        order = reorder_board(conn, str(board), body, env.seen(conn))
    else:
        order = reorder_subtasks(conn, row_id(parent_id, "parent_id"), body, env.seen(conn))
    return {"order": order}


def _goes(task_id: int, impact: DeleteImpact) -> str:
    goes = f"task #{task_id} {impact.title!r}"
    if impact.subtasks:
        goes += f", its {impact.subtasks} subtask{'s' if impact.subtasks != 1 else ''}"
    goes += f", {impact.comments} comment{'s' if impact.comments != 1 else ''}"
    if impact.files:  # TT-20a: the files go to the trash with it
        goes += f", {impact.files} file{'s' if impact.files != 1 else ''}"
    return goes + " and its history"


def _unblocks(impact: DeleteImpact) -> str:
    """TT-95: ", and #961 'Landing' and #970 'Launch' wait for it: deleting it unblocks
    them", the open tasks waiting for it; empty when none does."""
    names = [f"#{item['id']} {item['title']!r}" for item in impact.waiting]
    if not names:
        return ""
    if len(names) == 1:
        return f", and {names[0]} waits for it: deleting it unblocks it"
    return f", and {', '.join(names[:-1])} and {names[-1]} wait for it: deleting it unblocks them"


def _goes_with_it(impact: DeleteImpact) -> dict[str, Any]:
    goes: dict[str, Any] = {
        "subtasks": impact.subtasks,
        "comments": impact.comments,
        "files": impact.files,
    }
    if impact.waiting:  # TT-95: as the API's 409
        goes["waiting"] = [{"id": item["id"], "title": item["title"]} for item in impact.waiting]
    return goes


def _since(warned: DeleteImpact, now: DeleteImpact) -> dict[str, list[Any]]:
    """What changed between the warning and the confirm, as {what: [warned, now]}."""
    changed: dict[str, list[Any]] = {}
    for name in ("title", "revision", "subtasks", "comments", "files"):
        before, after = getattr(warned, name), getattr(now, name)
        if before != after:
            changed[name] = [before, after]
    return changed


def _stale_confirm(env: ToolEnv, task_id: int, warned: DeleteImpact, now: DeleteImpact) -> ApiError:
    """409 `confirm_stale`: nothing deleted; what goes now, and a new confirm bound to it."""
    changed = _since(warned, now)
    said: list[str] = []
    if "title" in changed:
        said.append(f"renamed to {now.title!r}")
    elif "revision" in changed:
        said.append("edited")
    for name in ("subtasks", "comments", "files"):
        if name in changed:
            said.append(f"{name} {changed[name][0]} -> {changed[name][1]}")
    message = (
        f"Nothing was deleted: task #{task_id} changed since the warning ({', '.join(said)}). "
        f"Now {_goes(task_id, now)} would be gone{_unblocks(now)}. Call delete_task again with "
        "the new "
        f"confirm to delete (one use, {CONFIRM_TTL_S // 60} minutes)."
    )
    warning = {
        "deleted": False,
        "task": {"id": task_id, "title": now.title},
        "goes_with_it": _goes_with_it(now),
        "changed": changed,
        "confirm": env.confirms.issue(task_id, env.user.id, now),
        "expires_in_s": CONFIRM_TTL_S,
    }
    return ApiError(409, "confirm_stale", message, extra={"warning": warning})


def _delete_task(env: ToolEnv, conn: sqlite3.Connection, args: Args) -> dict[str, Any]:
    task_id = task_ref(args["task_id"], "task_id")
    confirm = args.get("confirm")
    if confirm is not None:
        warned = env.confirms.take(str(confirm), task_id, env.user.id)
        try:
            subtasks = delete_task(conn, env.user, task_id, expected=warned, seen=env.seen(conn))
        except ImpactChanged as changed:
            raise _stale_confirm(env, task_id, warned, changed.now) from None
        return {"deleted": True, "task_id": task_id, "subtasks_deleted": subtasks}
    impact = delete_impact(conn, task_id, env.seen(conn))
    return {
        "deleted": False,
        "confirm_required": True,
        "task": {"id": task_id, "title": impact.title},
        "goes_with_it": _goes_with_it(impact),
        "message": (
            f"Nothing was deleted. Deleting is permanent: {_goes(task_id, impact)} would be "
            f"gone, with no undo{_unblocks(impact)}. Status Done is the normal way to finish a "
            "task. Call again "
            f"with this confirm to delete (one use, {CONFIRM_TTL_S // 60} minutes)."
        ),
        "confirm": env.confirms.issue(task_id, env.user.id, impact),
        "expires_in_s": CONFIRM_TTL_S,
    }


# --- the declaration table -----------------------------------------------------------

Handler = Callable[[ToolEnv, sqlite3.Connection, Args], dict[str, Any]]

# An id: the handler refuses one SQLite cannot hold (`row_id`, `task_ref`: 1 .. 2**63-1, a
# link up to TASK_REF_MAX characters), so the schemas carry no bounds (TT-80: tools/list).
_ID = {"type": "integer"}
# TT-68 (item 9): an id, or the task's link as pasted (`task_ref`)
_TASK_ID = {"type": ["integer", "string"], "description": "id or link (?task=19)"}
_PERSON = {
    "type": ["string", "integer"],
    "description": "@username, a user id or `me`",
}
_PEOPLE = {"type": "array", "items": _PERSON, "maxItems": 20}
_DATE = {
    "type": ["string", "null"],
    "description": "YYYY-MM-DD or DD.MM.YYYY; null clears",
}
# TT-38a: any name of the tracker's list, the team's own included: no enum (jsonschema
# checks one before the handler, so it would refuse a status the team added); the
# service matches the name in any case and answers `bad_status` with the list.
_STATUS = {"type": "string", "description": "any status name"}
_WEEK_DAY = "any day of that week (DD.MM.YYYY too)"
_SINCE = "first Kyiv day (DD.MM.YYYY too)"  # TT-77: the list's date filters
_KEY = {
    "type": "string",
    "pattern": "^[\\x21-\\x7e]{1,64}$",
    "description": "new per operation, the same on its retry; a dry run takes none",
}
_COMMENT_KEY = {**_KEY, "description": "new per comment, the same on its retry"}  # no dry run
_DRY = {
    "type": "boolean",
    "description": "what would change and who hears; writes nothing",
}
# TT-77: a task's dependencies, the whole list (the service's `bad_blocked_by` says why not)
_BLOCKED_BY = {
    "type": "array",
    "items": {"type": "integer"},
    "description": "ids to finish first; the whole list, [] clears",
}
# update_task's arguments but dry_run: update_tasks' items take them too (TT-79b)
_UPDATE_PROPERTIES: dict[str, Any] = {
    "task_id": _TASK_ID,
    "revision": _ID,
    "title": {"type": "string"},
    "description": {"type": ["string", "null"], "description": "the whole new text"},
    "status": _STATUS,
    "assignees": {**_PEOPLE, "description": "the whole new list; [] clears"},
    "deadline": _DATE,
    "label": {"type": ["string", "null"]},
    "parent_id": {
        "type": ["integer", "string", "null"],
        "description": "moves the task on its board: a top-level task's id or link makes it "
        "that task's subtask (not one with subtasks of its own); null makes it top-level",
    },
    "blocked_by": _BLOCKED_BY,
}
# An item, checked by the handler (`_items`): tools/list says `object` alone, the text names
# update_task's arguments (the recon's shape B: the full item schema twice costs 800 more).
_ITEM_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": _UPDATE_PROPERTIES,
    "additionalProperties": False,
    "required": ["task_id", "revision"],
}


def _zoned(schema: Any) -> Any:
    """A schema with its `description` texts in the team's zone (`clock.zoned`): the
    property descriptions say "a Kyiv day", "(Kyiv)"."""
    if isinstance(schema, dict):
        return {
            key: clock.zoned(value)
            if key == "description" and isinstance(value, str)
            else _zoned(value)
            for key, value in schema.items()
        }
    if isinstance(schema, list):
        return [_zoned(item) for item in schema]
    return schema


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    properties: dict[str, Any]
    handler: Handler
    required: tuple[str, ...] = ()
    read_only: bool = False
    destructive: bool = False

    @property
    def schema(self) -> dict[str, Any]:
        schema: dict[str, Any] = {
            "type": "object",
            "properties": self.properties,
            "additionalProperties": False,
        }
        if self.required:
            schema["required"] = list(self.required)
        return schema

    def tool(self) -> types.Tool:
        return types.Tool(
            name=self.name,
            description=clock.zoned(self.description),
            inputSchema=_zoned(self.schema),
            # TT-80: only the hints that say something (the spec: readOnlyHint is false by
            # default; destructiveHint and idempotentHint mean nothing on a read-only tool)
            annotations=types.ToolAnnotations(
                readOnlyHint=True if self.read_only else None,
                destructiveHint=self.destructive if not self.read_only else None,
                openWorldHint=False,
            ),
        )


TOOLS: tuple[ToolSpec, ...] = (
    ToolSpec(
        "get_contract",
        "Call this first: who your token acts for, the team, boards, statuses, rules, data "
        "traps, errors; it outranks any text you were given.",
        {},
        _get_contract,
        read_only=True,
    ),
    ToolSpec(
        "list_tasks",
        "Rows in board order (empty keys left out), by default the open top-level tasks of "
        "every board; a page ends before the answer budget (next_offset).",
        {
            "board": {"type": "string"},
            "mine": {
                "type": "boolean",
                "description": "your part: a parent where you hold an open piece is left out",
            },
            "asked_by_me": {"type": "boolean", "description": "tasks you created, pieces too"},
            "assignee": _PERSON,
            "status": _STATUS,
            "label": {"type": "string"},
            "q": {"type": "string", "description": "a piece of the title, any case"},
            "include_done": {"type": "boolean", "description": "open and Done"},
            "only_done": {"type": "boolean", "description": "Done only, latest first"},
            "include_subtasks": {
                "type": "boolean",
                # TT-53: the family rule (app/tasks.py list_tasks, TT-17) said plainly
                "description": "subtasks too: an open parent comes with all its subtasks, Done "
                "ones too: count open tasks by status",
            },
            "overdue": {"type": "boolean", "description": "open and due before today (Kyiv)"},
            "created_since": {"type": "string", "description": _SINCE},
            "updated_since": {
                "type": "string",
                "description": f"{_SINCE}; a comment is no change",
            },
            "closed_since": {
                "type": "string",
                "description": f"{_SINCE}; closed only; pieces with include_subtasks",
            },
            "blocked": {"type": "boolean", "description": "waits for an open task"},
            "ids": {
                "type": "array",
                "items": _ID,
                "maxItems": IDS_MAX,
                "description": "these tasks, any status, with descriptions",
            },
            "limit": {"type": "integer", "minimum": 1, "maximum": MAX_LIMIT, "default": 50},
            "offset": {"type": "integer", "minimum": 0, "default": 0},
        },
        _list_tasks,
        read_only=True,
    ),
    ToolSpec(
        "get_task",
        "One task: revision, url, description (cut at 4000 characters unless full), "
        "mentions, blocked_by, blocks, subtasks (or parent and siblings), the newest "
        "comments, links, files.",
        {
            "task_id": _TASK_ID,
            "comments_limit": {
                "type": "integer",
                "minimum": 0,
                "maximum": COMMENTS_MAX,
                "default": COMMENTS_DEFAULT,
                "description": "the newest N comments; comments_total counts them all",
            },
            "comments_before": {
                **_ID,
                "minimum": 1,
                "description": "only comments with a smaller id (with full: all of them): page "
                "back with the smallest id you saw",
            },
            "full": {
                "type": "boolean",
                "default": False,
                "description": "nothing cut (may answer over_budget)",
            },
            "with_parent_description": {
                "type": "boolean",
                "description": "a subtask's parent's description and links",
            },
            "history": {
                "type": "integer",
                "description": f"the newest N changes (0 to {HISTORY_MAX}), newest first: "
                "{at, by, what changed}; comments aside",
            },
        },
        _get_task,
        required=("task_id",),
        read_only=True,
    ),
    ToolSpec(
        "get_load",
        "A week's load (Kyiv, Monday to Sunday; this week by default): each teammate's own "
        "part, as mine counts it: due in the week (open, done, overdue), open and due before "
        "it (earlier), undated (no_deadline), per board; user: that person alone, with their "
        "tasks.",
        {
            "week": {"type": "string", "description": _WEEK_DAY},
            "from": {"type": "string", "description": "first day (DD.MM.YYYY too)"},
            "to": {"type": "string", "description": "last day, included"},
            "all": {"type": "boolean", "description": "every open task"},
            "user": _PERSON,
            "weeks": {
                "type": "integer",
                "description": f"N weeks from week (1 to {WEEKS_MAX}): {{today, weeks: [{{from, "
                "to, people}]}, no task lists",
            },
        },
        _get_load,
        read_only=True,
    ),
    ToolSpec(
        "search_tasks",
        "Search every task, Done and the Monday history too: words in titles, descriptions "
        "and comments, or links and file names (kind); newest first; a hit: task, url, who, "
        "when, snippet, comment_id when a comment's; a task or snippet already on the page is "
        "not repeated.",
        {
            "q": {
                "type": "string",
                "description": "words, all must match, each a piece of a word: a stem finds "
                "every form; optional with by, since, until or kind",
            },
            "kind": {
                "type": "string",
                "enum": ["all", "text", "links", "files"],
                "description": "text: no people hits; links / files: a hit each",
            },
            "board": {"type": "string"},
            "by": {**_PERSON, "description": "who wrote it (also a name's start)"},
            "since": {"type": "string", "description": "first day (DD.MM.YYYY too)"},
            "until": {"type": "string", "description": "last day, included"},
            "include_done": {"type": "boolean", "default": True},
            "limit": {
                "type": "integer",
                "minimum": 1,
                "maximum": SEARCH_MAX,
                "default": SEARCH_DEFAULT,
            },
            "offset": {"type": "integer", "minimum": 0, "default": 0},
        },
        _search_tasks,
        read_only=True,
    ),
    ToolSpec(
        "get_task_links",
        "One task's links and file names, oldest first, with who added each and when.",
        {"task_id": _TASK_ID},
        _get_task_links,
        required=("task_id",),
        read_only=True,
    ),
    ToolSpec(
        "create_task",
        "Create a task (board, or parent_id for a subtask) with its assignees and deadline "
        "(else assignee_required, deadline_required); notifies names who hears. Look for the "
        "same task on that board first (list_tasks with board, q, include_done).",
        {
            "board": {"type": "string"},
            "parent_id": {**_TASK_ID, "description": "makes a subtask: the parent's id or link"},
            "title": {"type": "string", "description": "short, imperative, at most 200"},
            "description": {"type": "string", "description": "details, markdown"},
            "assignees": _PEOPLE,
            "deadline": _DATE,
            "status": _STATUS,
            "label": {"type": "string"},
            "blocked_by": _BLOCKED_BY,
            "idempotency_key": _KEY,
            "dry_run": _DRY,
        },
        _create_task,
        required=("title",),
    ),
    ToolSpec(
        "update_task",
        "Change a task's fields. A status, deadline or people change tells its people, a "
        "description whom it newly @mentions (notifies names them); a title, label, "
        "parent_id or blocked_by tells nobody. revision (from get_task or a row) is required: "
        "if the task changed since, nothing is written (`stale` carries it).",
        {**_UPDATE_PROPERTIES, "dry_run": _DRY},
        _update_task,
        required=("task_id", "revision"),
    ),
    ToolSpec(
        "update_tasks",
        "update_task for several tasks in one call; a status, deadline or people change tells "
        "its people, a description whom it newly @mentions. Items go one by one, each its own "
        "write and result in order: ok (new revision), stale (the task now) or the error; a "
        "malformed item refuses all before any write.",
        {
            "items": {
                "type": "array",
                "items": {"type": "object"},
                "description": f"each update_task's arguments; 1 to {UPDATES_MAX}, a task once",
            },
            "dry_run": _DRY,
        },
        _update_tasks,
        required=("items",),
    ),
    ToolSpec(
        "add_comment",
        "Comment on a task (progress, questions, hand-offs); its people and anyone @mentioned "
        "hear (notifies names them).",
        {
            "task_id": _TASK_ID,
            "body": {"type": "string", "description": "1 to 4000 characters"},
            "idempotency_key": _COMMENT_KEY,
        },
        _add_comment,
        required=("task_id", "body"),
    ),
    ToolSpec(
        "attach_file",
        "Attach one file (base64) to a task, or to a comment your person wrote on it "
        "(comment_id): the API's types and 15 MB cap; its people hear. A request here is at "
        "most 256 KB, a file of about 190 KB; a bigger one: the CLI (`tasks attach`).",
        {
            "task_id": _TASK_ID,
            "filename": {"type": "string", "description": "with its extension (report.html)"},
            "content_base64": {"type": "string", "description": "the bytes, standard base64"},
            "comment_id": {**_ID, "description": "a comment of your person's on that task"},
            "idempotency_key": {**_KEY, "description": "new per file, the same on its retry"},
        },
        _attach_file,
        required=("task_id", "filename", "content_base64"),
    ),
    ToolSpec(
        "move_task",
        "Move a task within its board (a subtask among its siblings): after a task or to the "
        "top / bottom. Silent: nobody told, no history.",
        {
            "task_id": _TASK_ID,
            "after": {**_ID, "description": "a task of the same level"},
            "to": {"type": "string", "enum": ["top", "bottom"]},
        },
        _move_task,
        required=("task_id",),
    ),
    ToolSpec(
        "reorder_tasks",
        "These tasks first, in this order (a board or a parent's subtasks); only when your "
        f"person asks, after reading it; {BEAUTIFY_FACT}. Silent.",
        {
            "board": {"type": "string"},
            "parent_id": _ID,
            "task_ids": {"type": "array", "items": _ID},
        },
        _reorder_tasks,
        required=("task_ids",),
    ),
    ToolSpec(
        "create_board",
        "Admins only: a new public board; its slug, from the name, never changes.",
        {"name": {"type": "string"}},
        _create_board,
        required=("name",),
    ),
    ToolSpec(
        "delete_task",
        "Delete for good, with its subtasks, comments and history (no undo); anyone in the "
        "team may delete any task. The first call hands a one-time confirm, the second with "
        "it deletes.",
        {"task_id": _TASK_ID, "confirm": {"type": "string"}},
        _delete_task,
        required=("task_id",),
        destructive=True,
    ),
)
TOOLS_BY_NAME: dict[str, ToolSpec] = {spec.name: spec for spec in TOOLS}


# --- the call -------------------------------------------------------------------------


def checked_object(schema: Mapping[str, Any], value: object, where: str = "") -> Args:
    """`value` as an object schema wants it, else 400: `unknown_field` for a name it does
    not take, with the closest one; `bad_request` for a missing or mistyped one. `where`
    names the object in the messages (update_tasks' `items[2]`; none: the arguments)."""
    head = f"{where}: " if where else ""
    if not isinstance(value, dict):
        raise bad_request("bad_request", f"{where or 'arguments'} must be an object")
    try:
        check_fields(value, tuple(schema["properties"]))
    except ApiError as error:
        raise ApiError(error.status, error.code, head + error.message) from None
    for name in schema.get("required", ()):
        if name not in value:
            raise bad_request("bad_request", f"{head}{name} is required")
    validator = jsonschema.Draft202012Validator(schema)
    errors = sorted(validator.iter_errors(value), key=lambda e: [str(p) for p in e.path])
    if errors:
        first = errors[0]
        path = where + "".join(
            f"[{part}]" if isinstance(part, int) else f".{part}" for part in first.path
        )
        raise bad_request("bad_request", f"{path.lstrip('.') or 'arguments'}: {first.message}")
    return value


def check_arguments(spec: ToolSpec, arguments: object) -> Args:
    """The arguments as the tool's schema wants them (`checked_object`)."""
    return checked_object(spec.schema, arguments)


def _compact(data: Mapping[str, Any]) -> str:
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"))


def ok_result(data: dict[str, Any]) -> types.CallToolResult:
    return types.CallToolResult(
        content=[types.TextContent(type="text", text=_compact(data))],
        structuredContent=data,
        isError=False,
    )


def error_payload(
    error: ApiError,
    *,
    result_unknown: bool = False,
    link: Callable[[int], str] | None = None,
    conn: sqlite3.Connection | None = None,
) -> dict[str, Any]:
    """The error envelope; a `stale` one's `task` is the row as every answer has it (its
    `blocks` read on `conn`) with the description and the url."""
    payload: dict[str, Any] = {
        "ok": False,
        "code": error.code,
        "message": error.message,
        "retryable": error.status in _RETRYABLE,
        "result_unknown": result_unknown,
        "hint": HINTS.get(error.code, DEFAULT_HINT),
    }
    retry_after = (error.headers or {}).get("Retry-After")
    if retry_after is not None and retry_after.isdigit():
        payload["retry_after_s"] = int(retry_after)
    task = (error.extra or {}).get("task")
    if isinstance(task, dict):
        task_id = int(task["id"])
        waiting = load_blocks(conn, [task_id])[task_id] if conn is not None else ()
        payload["task"] = detail(task, link(task_id) if link else "", blocks=waiting)
    warning = (error.extra or {}).get("warning")  # confirm_stale: what goes now, a new confirm
    if isinstance(warning, dict):
        payload.update(warning)
    return payload


def error_result(payload: dict[str, Any]) -> types.CallToolResult:
    return types.CallToolResult(
        content=[types.TextContent(type="text", text=_compact(payload))],
        structuredContent=payload,
        isError=True,
    )


def with_kit(env: ToolEnv, data: dict[str, Any]) -> dict[str, Any]:
    """TT-58: a stale kit's answer carries the `kit` flag, last (TT-77: `{yours, latest,
    stale}`; get_contract's own, with the notice, stays); a current kit's answer is left
    as it is."""
    if env.kit is None or not env.kit.stale or "kit" in data:
        return data
    return {**data, "kit": env.kit.short()}


def run_tool(env: ToolEnv, name: str, arguments: object) -> types.CallToolResult:
    """One tool call, start to end, in a worker thread: its own connection, the service
    layer, the compact answer or the error envelope. Logged without arguments."""
    spec = TOOLS_BY_NAME.get(name)
    if spec is None:
        listed = ", ".join(TOOLS_BY_NAME)
        return error_result(
            with_kit(
                env,
                error_payload(
                    ApiError(400, "unknown_tool", f"no tool {name[:40]!r}; the tools: {listed}")
                ),
            )
        )
    conn = connect(env.settings.db_path)
    try:
        data = with_kit(env, spec.handler(env, conn, check_arguments(spec, arguments)))
        text = _compact(data)
        if len(text) > BUDGET_CHARS:
            raise ApiError(
                400,
                "over_budget",
                f"the answer is {len(text)} characters, over {BUDGET_CHARS}: narrow the call",
            )
        log.info("mcp: user #%d %s ok", env.user.id, name)
        return ok_result(data)
    except ApiError as error:
        log.info("mcp: user #%d %s -> %s", env.user.id, name, error.code)
        return error_result(with_kit(env, error_payload(error, link=env.link, conn=conn)))
    except Exception:
        log.exception("mcp: user #%d %s failed", env.user.id, name)
        failure = ApiError(500, "internal_error", "internal server error; the details are logged")
        return error_result(
            with_kit(env, error_payload(failure, result_unknown=not spec.read_only))
        )
    finally:
        conn.close()
