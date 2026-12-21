"""Activity events, notification recipients, the hold and the delivery outbox.

`emit()` writes an event inside the caller's transaction. The service write
(app/tasks.py, app/comments.py) then calls `queue_deliveries()` in the same
transaction (TT-42, the outbox): the recipients are resolved per the rules in
docs/API.md (Notifications: the base set per change, then each user's
`notify_mode`) and one `notification_deliveries` row is written per
recipient; an event nobody hears about is stamped `notified_at` at once.

The hold (TT-85, the owner's rule). A change to a task (`created`, `assigned`,
`status_changed`, `updated`) is not queued at once: each person has ONE timer, started
by their first held change and reset by every further one; it ends `HOLD_MINUTE` after
their last held change, or `HOLD_CEILING` after it started (`_Timer`, `_timers`). At its
end the loop's pass tells everything they did meanwhile: per task their events FOLD
into the net change (a create with its assignees is one "new task", a status that went
Done and back is nothing, an assignee added and another removed is one hand-over), a run
at a time (`_runs`: another person's told change between two of theirs ends a run), and
every fold's rows wait for the timer (`digest = 1`) and go together, one message per
person and outlet from that actor: the fold's own text for one task, a list for several
(`list_message`, `_attempt_list`). A comment, a mention or files of theirs on a task
release their held changes there first (`_release`), into rows that wait for the timer
too; a comment waits with them under its task's line unless it names someone
(`_waits_with_its_line`, `_line_cap`), else it goes at once with files, that task's
waiting line first (`_closed_by`). The events table keeps every event: the history is
untouched. The hold lives in the events table itself: a held event has no rows and no
`notified_at`; a released fold's rows hang on its LAST event (the carrier) and its other
events stay as they are, so a fold's events are always "this person's events on this
task after their previous boundary, up to the carrier" (a boundary: an event that has
rows, a stamp, or is a comment or a mention). A fold nobody hears is stamped; a timer
that ended more than `HOLD_HORIZON` before the pass sees it (a server that was down) is
never told.

After the commit `dispatch_events()` delivers the rows (a FastAPI
BackgroundTask after the response, or the bot's action): one text per
recipient in that recipient's language (TT-24: their choice, else their
Telegram's, else English; the sentences are in app/bot/i18n/) through
`Notifier.send()`. Every row is claimed before its send, so two senders never
send it twice, and a delivered row is never sent again. A failed send is
retried by `retry_due_deliveries()`, which the app's delivery loop runs every
few seconds (it also ends the timers): 1, 5, then 30 minutes after a
failure, six attempts in all. A 403 from Telegram (the person blocked the
bot) marks the chat (`users.bot_blocked_at`) and stops every delivery to that
person until they write to the bot again; any other 4xx but 429 is not
retried either. The event's `notified_at` is stamped when every recipient got
it. The default `LogNotifier` logs; TT-03 plugs the Telegram one
(`app/bot/notifier.py`) when a bot token is configured.

TT-67: a second outlet, Microsoft Teams. `notify_mode` decides WHO hears (above),
`users.notify_outlets` WHERE (`delivery_outlets`, the rule of rows): the outbox holds
one row per event, person AND outlet (`telegram` / `teams`), each claimed, sent,
retried and given up on its own, and `notified_at` waits for every row of both. A
Teams refusal (403 `MessageWritesBlocked`) stamps `teams_links.blocked_at` and gives
up only that person's `teams` rows; a Telegram 403 only their `telegram` rows. With
Teams on, the app's notifier is an `OutletRouter` (app/teams/setup.py); with it off
(no `TEAMS_*`, or no transport) every row is a `telegram` row, as before.

TT-75: the loop's pass also makes next week's copy of every Repeating task whose Done has
settled (app/repeats.py), right after the timers are released. The two `repeated` events
it writes are SILENT (told to nobody, stamped at their write, never a boundary of a
fold); the copy's `created` / `assigned` are the closer's held changes, inside their
timer, told as any create.
"""

from __future__ import annotations

import asyncio
import json
import logging
import sqlite3
import traceback
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, timedelta
from itertools import pairwise
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

from app.bot.client import redact_bot_token
from app.bot.i18n import DEFAULT_LANG, status_label, t
from app.bot.keyboards import BUTTON_TITLE_MAX, TaskButton, buttons_allowed
from app.bot.language import user_lang
from app.db import TIMESTAMP_FORMAT, connect, now_iso, to_iso
from app.teams import teams_available
from app.teams.links import mark_blocked, teams_reachable
from app.teams.transport import TeamsError
from app.users import User, first_names, get_user, list_assignable_users

log = logging.getLogger(__name__)

EVENT_TYPES: tuple[str, ...] = (
    "created",
    "assigned",
    "status_changed",
    "comment_added",
    "updated",
    "mentioned",  # TT-35: one per person newly named by `@username` (app/mentions.py)
    # TT-20a (app/attachments.py): files sent to a task (one event per request; a comment's
    # files ride its `comment_added`), and a file deleted or evicted (the trail only).
    "attachment_added",
    "attachment_removed",
    # TT-75 (app/repeats.py): a Repeating task set Done came back as next week's copy; one
    # `{from_id, to_id}` on each of the two tasks (the source's is the once-only guard).
    "repeated",
)

# What a user in notify mode `all` receives on every task (never `updated`; TT-71: a
# deadline move reaches the task's people, not the whole team).
BROADCAST_TYPES: tuple[str, ...] = (
    "created",
    "assigned",
    "status_changed",
    "comment_added",
    "attachment_added",
)
# TT-20a: told to nobody, never held and no boundary of a fold (a file deleted between
# two status changes does not split their fold): stamped as it is written.
# TT-75: `repeated` too (written before the copy's held create, a boundary would swallow
# it: the copy's people would never hear "Assigned to you").
SILENT_TYPES: tuple[str, ...] = ("attachment_removed", "repeated")
# Addressed to one person, who receives it in mode `mine` whether or not they are on the
# task, and in `all`; never broadcast to the others (TT-35: a mention).
DIRECT_TYPES: tuple[str, ...] = ("mentioned",)

# TT-85: the hold. These kinds are held and folded; a comment and a mention go at once
# (each releasing its writer's held changes on that task first, `_release`).
HELD_TYPES: tuple[str, ...] = ("created", "assigned", "status_changed", "updated")
# One timer per person: their first held change starts it, every further one resets it to
# this; at its end everything they changed meanwhile is told, one message per person and
# outlet (the owner, 2026-10-01). Zero means no hold: each write's changes fold on their
# own and go at once, no lists (the test suite's default, tests/conftest.py).
HOLD_MINUTE = timedelta(seconds=60)
# A person who never stops is told this long after their timer started; their next change
# starts a new one (the orchestrator's default).
HOLD_CEILING = timedelta(minutes=10)
# A timer that ended longer ago than this when the pass sees it is never told (a server
# that was down that long). Not shorter than the ceiling: `_fold_members` reads a fold
# back over HOLD_CEILING, and a dropped timer's events must stay outside it.
HOLD_HORIZON = timedelta(minutes=10)
assert HOLD_HORIZON >= HOLD_CEILING
# A long list goes in parts of at most this many tasks and characters (`list_parts`).
LIST_PART_TASKS = 20
LIST_PART_CHARS = 4000

_TITLE_MAX = 80
# A subtask's notification names its parent first; the parent is context, so shorter.
_PARENT_TITLE_MAX = 40
COMMENT_EXCERPT_MAX = 200

# The outbox (TT-42). After a failed attempt the next one waits 1, 5, then 30
# minutes (30 again for the later ones); the sixth failure gives up.
RETRY_DELAYS: tuple[timedelta, ...] = (
    timedelta(minutes=1),
    timedelta(minutes=5),
    timedelta(minutes=30),
)
MAX_ATTEMPTS = 6
# A sender owns a row this long; a crash mid-send frees it after that.
CLAIM_FOR = timedelta(minutes=2)
# A fresh row is left to the dispatch that follows its write this long before
# the loop may take it (the claim keeps the two apart either way).
LOOP_GRACE = timedelta(seconds=30)
# The loop's pass: the retries that are due, and the timers that ended (5 s, so a change
# is told 60-65 s after the person's last).
DELIVERY_TICK_SECONDS = 5.0
RETRY_BATCH = 100
_ERROR_MAX = 300

_HELD_SQL = "(" + ", ".join(f"'{kind}'" for kind in HELD_TYPES) + ")"
# The last boundary of `e`'s person on `e`'s task before the id given: an event that
# ends a held run (a comment, a mention or files sent, one already told or stamped, or
# a released fold's carrier, which has rows); 0 when there is none. A silent event
# (TT-20a: a file deleted) is never one. `e` is held while no boundary follows it; a
# released fold is the carrier and its held events after the boundary.
_LAST_BOUNDARY_SQL = (
    "SELECT coalesce(max(b.id), 0) FROM events b WHERE b.task_id = e.task_id "
    "AND b.actor_id IS e.actor_id AND b.id < ? "
    "AND b.type NOT IN ('attachment_removed', 'repeated') "
    "AND (b.notified_at IS NOT NULL "
    "OR b.type NOT IN ('created', 'assigned', 'status_changed', 'updated') "
    "OR EXISTS (SELECT 1 FROM notification_deliveries r WHERE r.event_id = b.id))"
)
assert all(f"'{kind}'" in _LAST_BOUNDARY_SQL for kind in (*HELD_TYPES, *SILENT_TYPES))
_NO_LIMIT = 2**63 - 1


# TT-67: where a notification goes. `users.notify_mode` decides who hears,
# `users.notify_outlets` where: `telegram`, `teams` or `both` (`delivery_outlets`).
TELEGRAM = "telegram"
TEAMS = "teams"
OUTLETS: tuple[str, ...] = (TELEGRAM, TEAMS)


class Notifier(Protocol):
    """Delivers one notification. `url` is the task's deep link (the text carries
    it too); a notifier may offer it as a button. Raising means "not delivered"."""

    def send(self, user: User, text: str, url: str | None = None) -> None: ...


@runtime_checkable
class OutletNotifier(Protocol):
    """A notifier that knows more than Telegram (TT-67): `outlets` names what it sends
    to, `send(..., outlet)` picks one. The outbox sends a `telegram` row exactly as
    before (`send(user, text, url)`) and any other row with `outlet=`."""

    @property
    def outlets(self) -> tuple[str, ...]: ...

    def send(
        self, user: User, text: str, url: str | None = None, outlet: str = TELEGRAM
    ) -> None: ...


@runtime_checkable
class ListNotifier(Protocol):
    """A notifier that sends a list (TT-79): one part of a person's list from one actor
    as one message, with one "Open" button per task (`buttons`, in the text's order)
    where `send` has one link; `outlet` as `OutletNotifier.send`'s. The outbox gives a
    notifier without it the part's text through `send`, without buttons."""

    def send_list(
        self, user: User, text: str, buttons: Sequence[TaskButton], outlet: str = TELEGRAM
    ) -> None: ...


@runtime_checkable
class MarkupNotifier(Protocol):
    """A notifier that sends one Telegram message with its own buttons (TT-100: the
    "Get my sign-in link" button under `access.approved` from the admin routes)."""

    def send_markup(self, user: User, text: str, markup: dict[str, Any]) -> None: ...


class OutletOffError(ValueError):
    """A row for an outlet this server does not send to now (Teams switched off after
    the row was written): given up at once, never retried."""


class LogNotifier:
    """Default notifier: writes the message to the log instead of Telegram (TT-67: and
    instead of any other outlet it is asked for, naming it; TT-79: a list with the tasks
    its buttons open)."""

    outlets: tuple[str, ...] = OUTLETS

    def send(self, user: User, text: str, url: str | None = None, outlet: str = TELEGRAM) -> None:
        if outlet == TELEGRAM:
            log.info("notify user #%d (%s): %s", user.id, user.name, text)
        else:
            log.info("notify user #%d (%s) via %s: %s", user.id, user.name, outlet, text)

    def send_list(
        self, user: User, text: str, buttons: Sequence[TaskButton], outlet: str = TELEGRAM
    ) -> None:
        opens = ", ".join(f"#{button.task_id}" for button in buttons)
        self.send(user, f"{text}\n[open: {opens}]", None, outlet)


class OutletRouter:
    """`app.state.notifier` once Teams is on (TT-67, app/teams/setup.py): one notifier
    per outlet, the Telegram one as it was. The four callers keep passing this one
    object (the routes' Dispatcher, the delivery loop, the MCP door, the bot's
    actions); a call without `outlet` is Telegram's."""

    def __init__(self, telegram: Notifier, teams: Notifier | None = None) -> None:
        self.telegram = telegram
        self.teams = teams

    @property
    def outlets(self) -> tuple[str, ...]:
        return OUTLETS if self.teams is not None else (TELEGRAM,)

    def send(self, user: User, text: str, url: str | None = None, outlet: str = TELEGRAM) -> None:
        if outlet == TELEGRAM:
            self.telegram.send(user, text, url)
        elif outlet == TEAMS and self.teams is not None:
            self.teams.send(user, text, url)
        else:
            raise OutletOffError(f"{outlet} is off on this server; not sent")

    def send_markup(self, user: User, text: str, markup: dict[str, Any]) -> None:
        """Telegram only: its buttons, or the bare text from a notifier without them."""
        if isinstance(self.telegram, MarkupNotifier):
            self.telegram.send_markup(user, text, markup)
        else:
            self.telegram.send(user, text)

    def send_list(
        self, user: User, text: str, buttons: Sequence[TaskButton], outlet: str = TELEGRAM
    ) -> None:
        if outlet == TELEGRAM:
            _list_to(self.telegram, user, text, buttons)
        elif outlet == TEAMS and self.teams is not None:
            _list_to(self.teams, user, text, buttons)
        else:
            raise OutletOffError(f"{outlet} is off on this server; not sent")


def _list_to(notifier: Notifier, user: User, text: str, buttons: Sequence[TaskButton]) -> None:
    """One outlet's notifier sends a list's part: with its buttons when it can (TT-79)."""
    if isinstance(notifier, ListNotifier):
        notifier.send_list(user, text, buttons)
    else:
        notifier.send(user, text)


def emit(
    conn: sqlite3.Connection,
    task_id: int,
    actor_id: int | None,
    type: str,  # the contract names the field `type`
    payload: dict[str, Any],
) -> int:
    """Insert one event (caller owns the transaction); return its id."""
    if type not in EVENT_TYPES:
        raise ValueError(f"unknown event type {type!r}")
    cur = conn.execute(
        "INSERT INTO events (task_id, actor_id, type, payload, created_at) VALUES (?, ?, ?, ?, ?)",
        (task_id, actor_id, type, json.dumps(payload, ensure_ascii=False), now_iso()),
    )
    event_id = cur.lastrowid
    assert event_id is not None
    return event_id


def _payload(row: sqlite3.Row) -> dict[str, Any]:
    try:
        value = json.loads(row["payload"] or "{}")
    except json.JSONDecodeError:
        return {}
    return value if isinstance(value, dict) else {}


def _at(stamp: str) -> datetime:
    return datetime.strptime(stamp, TIMESTAMP_FORMAT).replace(tzinfo=UTC)


def task_assignee_ids(conn: sqlite3.Connection, task_id: int) -> list[int]:
    """The task's assignees now, in the order they were added."""
    rows = conn.execute(
        "SELECT user_id FROM task_assignees WHERE task_id = ? ORDER BY added_at, rowid",
        (task_id,),
    ).fetchall()
    return [int(row["user_id"]) for row in rows]


def _mentioned_id(payload: dict[str, Any]) -> list[int]:
    """The person a `mentioned` event names (`{user_id, kind, ref_id, line}`)."""
    user_id = payload.get("user_id")
    return [user_id] if isinstance(user_id, int) and not isinstance(user_id, bool) else []


def _named_in_comment(conn: sqlite3.Connection, comment_id: object) -> set[int]:
    """Who a comment names (TT-35): they get the mention, not the "new comment" too."""
    if not isinstance(comment_id, int):
        return set()
    rows = conn.execute(
        "SELECT user_id FROM mentions WHERE kind = 'comment' AND ref_id = ?", (comment_id,)
    ).fetchall()
    return {int(row["user_id"]) for row in rows}


def _ids(value: object) -> list[int]:
    if not isinstance(value, list):
        return []
    return [item for item in value if isinstance(item, int) and not isinstance(item, bool)]


def _added_ids(payload: dict[str, Any]) -> list[int]:
    """Users an `assigned` event added (`{added, removed}`; legacy `{from, to}` too)."""
    if "added" in payload:
        return _ids(payload.get("added"))
    target = payload.get("to")
    if isinstance(target, dict) and isinstance(target.get("id"), int):
        return [int(target["id"])]
    return []


def _removed_ids(payload: dict[str, Any]) -> list[int]:
    """Users an `assigned` event removed (legacy `{from, to}`: the one it replaced)."""
    if "removed" in payload:
        return _ids(payload.get("removed"))
    source = payload.get("from")
    if isinstance(source, dict) and isinstance(source.get("id"), int):
        return [int(source["id"])]
    return []


# --- the fold (TT-71) ---------------------------------------------------------------------


@dataclass
class Fold:
    """What one run of a person's held events on one task adds up to: the net change.

    `added` / `removed` read as the net change of the assignee list (a name added
    and removed again inside the fold is no change, as the site's history folds
    them); `status` and `deadline` are (the first `from`, the last `to`), None when
    they end where they started. Title, description, label and blocked_by (TT-77)
    edits are carried (the history shows them) but told to nobody."""

    events: list[sqlite3.Row]
    created: bool = False
    added: list[int] = field(default_factory=list)
    removed: list[int] = field(default_factory=list)
    status: tuple[str, str] | None = None
    deadline: tuple[str | None, str | None] | None = None

    @property
    def last(self) -> sqlite3.Row:
        return self.events[-1]

    @property
    def task_id(self) -> int:
        return int(self.last["task_id"])

    @property
    def actor_id(self) -> int | None:
        actor = self.last["actor_id"]
        return int(actor) if actor is not None else None

    @property
    def hand_over(self) -> bool:
        """The task changed hands: someone came and someone left (not a create)."""
        return not self.created and bool(self.added) and bool(self.removed)


def _deadline_change(payload: Mapping[str, Any]) -> dict[str, Any] | None:
    """An `updated` payload's deadline change (`{from, to}`), None when it moved none."""
    changes = payload.get("changes")
    change = changes.get("deadline") if isinstance(changes, dict) else None
    return change if isinstance(change, dict) else None


def fold_of(events: Sequence[sqlite3.Row]) -> Fold:
    """The net change of one person's consecutive events on one task, in id order."""
    fold = Fold(list(events))
    # [the first `from`, the last `to`] of the status and of the deadline.
    status: list[str] = []
    deadline: list[str | None] = []
    for event in events:
        kind = str(event["type"])
        payload = _payload(event)
        if kind == "created":
            fold.created = True
        elif kind == "assigned":
            for user_id in _added_ids(payload):
                if user_id in fold.removed:
                    fold.removed.remove(user_id)
                elif user_id not in fold.added:
                    fold.added.append(user_id)
            for user_id in _removed_ids(payload):
                if user_id in fold.added:
                    fold.added.remove(user_id)
                elif user_id not in fold.removed:
                    fold.removed.append(user_id)
        elif kind == "status_changed":
            first = status[0] if status else str(payload.get("from", "?"))
            status = [first, str(payload.get("to", "?"))]
        elif kind == "updated":
            change = _deadline_change(payload)
            if change is not None:
                moved_from = deadline[0] if deadline else change.get("from")
                deadline = [moved_from, change.get("to")]
    if fold.created:
        fold.removed = []  # a new task had nobody to lose
    if len(status) == 2 and status[0] != status[1]:
        fold.status = (status[0], status[1])
    if len(deadline) == 2 and deadline[0] != deadline[1]:
        fold.deadline = (deadline[0], deadline[1])
    return fold


# --- who hears ----------------------------------------------------------------------------


def delivery_outlets(conn: sqlite3.Connection, user: User) -> tuple[str, ...]:
    """Where one recipient's notification goes, one outbox row per outlet (TT-67, the
    rule of rows; `notify_mode` has already decided that they hear it): `telegram` ->
    Telegram; `teams` -> Teams when it is reachable for them (on here, linked, not
    blocked: app/teams/links.py `teams_reachable`), else Telegram; `both` -> Telegram
    and, when reachable, Teams. A switch never silently mutes anyone: only the mode
    `off` does. Someone with no Telegram chat and a reachable Teams one: Teams alone."""
    choice = user.notify_outlets
    if choice == TELEGRAM or not teams_reachable(conn, user.id):
        return (TELEGRAM,)
    if choice == TEAMS or user.telegram_id is None:
        return (TEAMS,)
    return (TELEGRAM, TEAMS)


def _eligible(
    conn: sqlite3.Connection, user: User, actor_id: object, require_telegram: bool
) -> bool:
    """Active, not the actor, and (with `require_telegram`) somewhere to send to: a
    Telegram chat, or (TT-67) a reachable Teams chat the person's outlets use."""
    if not user.is_active or user.id == actor_id:
        return False
    if not require_telegram or user.telegram_id is not None:
        return True
    return TEAMS in delivery_outlets(conn, user)


def _pick(
    conn: sqlite3.Connection,
    base_ids: Sequence[int],
    *,
    actor_id: object,
    involved: set[int],
    broadcast: bool,
    direct: bool = False,
    skip: set[int] | None = None,
    require_telegram: bool = True,
    board_id: int,
) -> list[User]:
    """The base set through each user's `notify_mode`, then the `all` watchers when the
    change is broadcast. The actor is left out, only active users, de-duplicated. TT-93:
    only the people who see the task's board (`visible_board_ids`): the base set its
    viewers and the admin on the task; the broadcast its viewers alone (`hearing`), so a
    private board's news never reaches a watcher who is not on its list."""
    from app.boards import visible_board_ids  # late: app.boards -> app.statuses -> here

    def sees(user: User, hearing: bool = False) -> bool:
        return board_id in visible_board_ids(conn, user, bearer=False, hearing=hearing)

    seen: set[int] = set(skip or ())
    recipients: list[User] = []
    for user_id in base_ids:
        if user_id in seen:
            continue
        seen.add(user_id)
        user = get_user(conn, user_id)
        if user is None or not _eligible(conn, user, actor_id, require_telegram):
            continue
        if not sees(user):
            continue
        if (user.notify_mode == "mine" and (direct or user.id in involved)) or (
            user.notify_mode == "all"
        ):
            recipients.append(user)
    if broadcast:
        rows = conn.execute(
            "SELECT * FROM users WHERE notify_mode = 'all' AND state = 'active' ORDER BY id"
        ).fetchall()
        for row in rows:
            user = User.from_row(row)
            if user.id in seen:
                continue
            seen.add(user.id)
            if _eligible(conn, user, actor_id, require_telegram) and sees(user, hearing=True):
                recipients.append(user)
    return recipients


def fold_recipients(
    conn: sqlite3.Connection, fold: Fold, require_telegram: bool = True
) -> list[User]:
    """Who hears about a fold (docs/API.md, Notifications).

    1. The base set, the union over what the fold changed: a create -> the people
       it assigned; a hand-over (someone added and someone removed) -> the task's
       assignees now and its author (TT-71: the new people, the ones who stay, the
       author); other assignee changes -> the people added (the removed ones are
       not told); a status -> every assignee and the author; a deadline -> every
       assignee and the author. Title, description, label, blocked_by: nobody.
    2. Each user's `notify_mode`: `mine` keeps a base user who is involved in the
       task now (an assignee or its author); `all` keeps every base user and also
       hears every create, assignee change and status on every task (never a
       deadline alone); `off` hears nothing.
    """
    task = conn.execute(
        "SELECT creator_id, board_id FROM tasks WHERE id = ?", (fold.task_id,)
    ).fetchone()
    if task is None:
        return []
    assignees = task_assignee_ids(conn, fold.task_id)
    people = [*assignees, int(task["creator_id"])]
    base: list[int] = []
    broadcast = False
    if fold.created:
        base += fold.added
        broadcast = True
    elif fold.added or fold.removed:
        base += people if fold.hand_over else fold.added
        broadcast = True
    if fold.status is not None:
        base += people
        broadcast = True
    if fold.deadline is not None:
        base += people
    return _pick(
        conn,
        base,
        actor_id=fold.actor_id,
        involved=set(people),
        broadcast=broadcast,
        require_telegram=require_telegram,
        board_id=int(task["board_id"]),
    )


def resolve_recipients(
    conn: sqlite3.Connection, event: sqlite3.Row, require_telegram: bool = True
) -> list[User]:
    """Who hears about one event.

    A held kind (`created`, `assigned`, `status_changed`, `updated`) is a fold of
    one (`fold_recipients`). `comment_added` -> every assignee, the creator, every
    earlier comment author, but the people the comment names (TT-35: one message
    each, the mention wins); `mentioned` -> the person it names, in mode `mine`
    whether or not they are on the task (DIRECT_TYPES). Modes as in
    `fold_recipients`; `all` users get every comment on every task.

    TT-20a: `attachment_added` (files sent to the task) -> the comment's audience:
    every assignee, the creator, every comment author; `attachment_removed` -> nobody.

    Always: the actor is excluded, only active users, de-duplicated. With
    `require_telegram` (the production setting) users without a
    `telegram_id` are skipped too, since there is nowhere to send to (TT-67: unless a
    reachable Teams chat is where their notifications go, `delivery_outlets`).
    """
    kind = str(event["type"])
    if kind in HELD_TYPES:
        return fold_recipients(conn, fold_of([event]), require_telegram)
    if kind in SILENT_TYPES:
        return []
    task_id = int(event["task_id"])
    task = conn.execute(
        "SELECT creator_id, board_id FROM tasks WHERE id = ?", (task_id,)
    ).fetchone()
    if task is None:
        return []
    payload = _payload(event)
    assignees = task_assignee_ids(conn, task_id)
    involved = {*assignees, int(task["creator_id"])}
    base_ids: list[int] = []
    # Left out of this event entirely (the base set and the broadcast alike).
    skip: set[int] = set()
    if kind == "comment_added":
        base_ids = [*assignees, int(task["creator_id"])]
        comment_id = payload.get("comment_id")
        if isinstance(comment_id, int):
            rows = conn.execute(
                "SELECT author_id FROM comments WHERE task_id = ? AND id < ? ORDER BY id",
                (task_id, comment_id),
            ).fetchall()
            base_ids.extend(int(r["author_id"]) for r in rows)
        skip = _named_in_comment(conn, comment_id)
    elif kind == "attachment_added":
        # TT-20a: a comment's audience: the assignees, the author, everyone who commented.
        base_ids = [*assignees, int(task["creator_id"])]
        rows = conn.execute(
            "SELECT author_id FROM comments WHERE task_id = ? ORDER BY id", (task_id,)
        ).fetchall()
        base_ids.extend(int(r["author_id"]) for r in rows)
    elif kind == "mentioned":
        base_ids = _mentioned_id(payload)
    return _pick(
        conn,
        base_ids,
        actor_id=event["actor_id"],
        involved=involved,
        broadcast=kind in BROADCAST_TYPES,
        direct=kind in DIRECT_TYPES,
        skip=skip,
        require_telegram=require_telegram,
        board_id=int(task["board_id"]),
    )


# --- what they read -----------------------------------------------------------------------


def _one_line(text: str, limit: int = _TITLE_MAX) -> str:
    flat = " ".join(text.split())
    return flat if len(flat) <= limit else flat[: limit - 3].rstrip() + "..."


def task_link(public_url: str, task_id: int) -> str:
    """The dashboard deep link to one task (the dashboard honours `?task=`)."""
    return f"{public_url.rstrip('/')}/?task={task_id}"


def _ref(task_id: int, task_title: str, parent_id: int | None, parent_title: str | None) -> str:
    ref = f"#{task_id} {_one_line(task_title)}"
    if parent_id is not None:
        parent = _one_line(parent_title or "", _PARENT_TITLE_MAX)
        ref = f"#{parent_id} {parent} > {ref}"
    return ref


def name_labels(conn: sqlite3.Connection) -> dict[int, str]:
    """How a message names each teammate: as the site's history does, the first name,
    or "Ivan Kh." / "Ivan Sh." when two share it (app/users.py `first_names`)."""
    labels = first_names(list_assignable_users(conn))
    for row in conn.execute("SELECT id, name FROM users").fetchall():
        labels.setdefault(int(row["id"]), _label({}, int(row["id"]), str(row["name"])))
    return labels


def _label(names: Mapping[int, str], user_id: int | None, full_name: str | None = None) -> str:
    if user_id is not None and user_id in names:
        return names[user_id]
    if full_name:
        return (full_name.split() or [full_name])[0]
    return f"#{user_id}" if user_id is not None else "?"


def _listed(lang: str, names: Mapping[int, str], user_ids: Sequence[int]) -> str:
    """The people joined as the site's `joinNames` does: Dave; Dave and Erin; Ann,
    Ben and Cid."""
    labels = [_label(names, user_id) for user_id in user_ids]
    if len(labels) <= 1:
        return "".join(labels)
    return f"{', '.join(labels[:-1])} {t(lang, 'notification.and')} {labels[-1]}"


def _short_date(value: str, today: date) -> str:
    """`2026-10-09` as the site's table shows it: `09.10`, with the year when it is
    not this year (`09.10.2027`)."""
    parts = value.split("-")
    if len(parts) != 3:
        return value
    year, month, day = parts
    return f"{day}.{month}" if year == str(today.year) else f"{day}.{month}.{year}"


def _assignment_line(
    fold: Fold,
    lang: str,
    ref: str,
    actor: str,
    by: str,
    recipient_id: int | None,
    names: Mapping[int, str],
) -> str:
    """The site's history sentence of an assignee change (`describeEvent`), the task
    named in it; "Assigned to you" to a person a plain add brought in."""
    me = fold.actor_id
    added, removed = fold.added, fold.removed
    added_others = [user_id for user_id in added if user_id != me]
    removed_others = [user_id for user_id in removed if user_id != me]
    if recipient_id is not None and recipient_id in added and not removed:
        return t(lang, "notification.assigned_to_you", ref=ref, by=by)
    if me in removed and added_others:
        return t(
            lang,
            "notification.hand_over",
            actor=actor,
            ref=ref,
            names=_listed(lang, names, added_others),
        )
    if me in added and removed_others:
        return t(
            lang,
            "notification.take_over",
            actor=actor,
            ref=ref,
            names=_listed(lang, names, removed_others),
        )
    if added_others and removed_others:
        return t(
            lang,
            "notification.reassigned",
            actor=actor,
            ref=ref,
            removed=_listed(lang, names, removed_others),
            added=_listed(lang, names, added_others),
        )
    if added:
        if added == [me]:
            return t(lang, "notification.joined", actor=actor, ref=ref)
        return t(
            lang, "notification.added", actor=actor, ref=ref, names=_listed(lang, names, added)
        )
    if removed == [me]:
        return t(lang, "notification.left", actor=actor, ref=ref)
    return t(
        lang, "notification.removed", actor=actor, ref=ref, names=_listed(lang, names, removed)
    )


def _created_line(
    fold: Fold,
    lang: str,
    ref: str,
    actor: str,
    by: str,
    recipient_id: int | None,
    names: Mapping[int, str],
) -> str:
    me = fold.actor_id
    others = [user_id for user_id in fold.added if user_id != me]
    if recipient_id is not None and recipient_id in fold.added:
        return t(lang, "notification.assigned_to_you", ref=ref, by=by)
    if not fold.added:
        return t(lang, "notification.created", ref=ref, by=by)
    if not others:
        return t(lang, "notification.created_self", actor=actor, ref=ref)
    listed = _listed(lang, names, others)
    if me in fold.added:
        return t(lang, "notification.created_self_and", actor=actor, ref=ref, names=listed)
    return t(lang, "notification.created_for", actor=actor, ref=ref, names=listed)


def fold_lines(
    fold: Fold,
    ref: str,
    actor_name: str | None,
    *,
    recipient_id: int | None = None,
    lang: str = DEFAULT_LANG,
    names: Mapping[int, str] | None = None,
    today: date | None = None,
) -> list[str]:
    """One line per thing the fold changed that a message tells: the create or the
    assignee change, the status, the deadline. Empty when it tells nothing."""
    labels = names or {}
    actor = _label(labels, fold.actor_id, actor_name)
    by = t(lang, "notification.by", name=actor_name) if actor_name else ""
    lines: list[str] = []
    if fold.created:
        lines.append(_created_line(fold, lang, ref, actor, by, recipient_id, labels))
    elif fold.added or fold.removed:
        lines.append(_assignment_line(fold, lang, ref, actor, by, recipient_id, labels))
    if fold.status is not None:
        old = status_label(lang, fold.status[0])
        new = status_label(lang, fold.status[1])
        lines.append(t(lang, "notification.status", ref=ref, old=old, new=new, by=by))
    if fold.deadline is not None:
        moved_to = fold.deadline[1]
        if moved_to:
            day = _short_date(moved_to, today or datetime.now(UTC).date())
            lines.append(t(lang, "notification.deadline", actor=actor, ref=ref, date=day))
        else:
            lines.append(t(lang, "notification.deadline_cleared", actor=actor, ref=ref))
    return lines


def format_fold(
    fold: Fold,
    task_title: str,
    actor_name: str | None,
    *,
    recipient_id: int | None = None,
    public_url: str | None = None,
    parent_id: int | None = None,
    parent_title: str | None = None,
    lang: str = DEFAULT_LANG,
    names: Mapping[int, str] | None = None,
    today: date | None = None,
) -> str:
    """A fold's message: its lines, then the task link (without `public_url`, none)."""
    ref = _ref(fold.task_id, task_title, parent_id, parent_title)
    lines = fold_lines(
        fold, ref, actor_name, recipient_id=recipient_id, lang=lang, names=names, today=today
    ) or [t(lang, "notification.updated", ref=ref)]
    text = "\n".join(lines)
    return f"{text}\n{task_link(public_url, fold.task_id)}" if public_url else text


def format_message(
    event: sqlite3.Row,
    task_title: str,
    actor_name: str | None,
    *,
    recipient_id: int | None = None,
    comment_body: str | None = None,
    public_url: str | None = None,
    parent_id: int | None = None,
    parent_title: str | None = None,
    lang: str = DEFAULT_LANG,
    names: Mapping[int, str] | None = None,
) -> str:
    """One event's message in `lang`, plus the task link on its own line.

    In English: `Assigned to you: #12 Title (by Ann)` (to a user a plain add
    brought in), `Ann added Ben to the task #12 Title` (TT-71: an assignee change
    names who came and who left, the site's history sentence: `Ann stepped off and
    handed the task #12 Title to Ben`), `Status of #12 Title: Working on it -> Done
    (by Ann)`, `Ann changed the deadline of #12 Title to 09.10`, `New comment on
    #12 Title from Ann: <first 200 chars>`, `New task #12 Title (by Ann)`, `Ann
    mentioned you in #12 Title: <the line>` (TT-35: the comment's first line, or
    the description's line that holds the handle, cut like a comment); the same
    sentences in Ukrainian and Russian, statuses shown in the language (stored
    English). A held kind is a fold of one (`format_fold`). Without `public_url`
    there is no link line. A subtask's event (`parent_id` given) names the parent
    first: `#12 Parent > #15 Subtask`, in every language; the link still opens
    the subtask.
    """
    kind = str(event["type"])
    if kind in HELD_TYPES:
        return format_fold(
            fold_of([event]),
            task_title,
            actor_name,
            recipient_id=recipient_id,
            public_url=public_url,
            parent_id=parent_id,
            parent_title=parent_title,
            lang=lang,
            names=names,
        )
    task_id = int(event["task_id"])
    ref = _ref(task_id, task_title, parent_id, parent_title)
    payload = _payload(event)
    who = t(lang, "notification.from", name=actor_name) if actor_name else ""
    if kind == "comment_added":
        body = comment_body if comment_body is not None else str(payload.get("excerpt", ""))
        files = _names_of(payload)
        if files and not body.strip():
            # TT-20a: a comment of files alone reads as their names
            line = t(lang, "notification.comment", ref=ref, who=who, body=_file_list(files))
        else:
            excerpt = _one_line(body, COMMENT_EXCERPT_MAX)
            line = t(lang, "notification.comment", ref=ref, who=who, body=excerpt)
            if files:
                count = _files_count(lang, len(files))
                line += t(lang, "notification.comment_files", files=count)
    elif kind == "attachment_added":
        files = _names_of(payload)
        line = t(
            lang,
            "notification.file_added" if len(files) == 1 else "notification.files_added",
            ref=ref,
            who=who,
            names=_file_list(files),
        )
    else:
        quoted = _one_line(str(payload.get("line") or ""), COMMENT_EXCERPT_MAX)
        line = t(lang, "notification.mentioned", name=actor_name or "?", ref=ref, line=quoted)
    return f"{line}\n{task_link(public_url, task_id)}" if public_url else line


# TT-20a: a message names at most three files, then "+N".
FILES_NAMED = 3
_FILE_NAME_MAX = 60


def _names_of(payload: Mapping[str, Any]) -> list[str]:
    """The file names an event's payload carries (a comment's `files`, an upload's
    `names`)."""
    names = payload.get("files", payload.get("names"))
    if not isinstance(names, list):
        return []
    return [name for name in names if isinstance(name, str)]


def _file_list(names: Sequence[str]) -> str:
    """`a.png, b.pdf, c.png +2`: the first three names, then how many more."""
    shown = ", ".join(_one_line(name, _FILE_NAME_MAX) for name in names[:FILES_NAMED])
    rest = len(names) - FILES_NAMED
    return f"{shown} +{rest}" if rest > 0 else shown


PLURAL_FORMS: tuple[str, ...] = ("one", "few", "many")


def plural_form(lang: str, count: int) -> str:
    """The plural form of `count` in `lang`, one of PLURAL_FORMS (English has no few)."""
    if lang not in ("uk", "ru"):
        return "one" if count == 1 else "many"
    if count % 10 == 1 and count % 100 != 11:
        return "one"
    if 2 <= count % 10 <= 4 and not 12 <= count % 100 <= 14:
        return "few"
    return "many"


def _files_count(lang: str, count: int) -> str:
    """`2 files`, `2 файли`, `5 файлов`."""
    return t(lang, f"notification.files_{plural_form(lang, count)}", n=count)


def _comment_body(conn: sqlite3.Connection, event: sqlite3.Row) -> str | None:
    comment_id = _payload(event).get("comment_id")
    if not isinstance(comment_id, int):
        return None
    row = conn.execute(
        "SELECT body FROM comments WHERE id = ? AND task_id = ?", (comment_id, event["task_id"])
    ).fetchone()
    return str(row["body"]) if row else None


def _moment(now: datetime | None) -> datetime:
    return (now or datetime.now(UTC)).astimezone(UTC)


def _event_row(conn: sqlite3.Connection, event_id: int) -> sqlite3.Row | None:
    row: sqlite3.Row | None = conn.execute(
        "SELECT e.*, t.title AS task_title, u.name AS actor_name, "
        "p.id AS parent_id, p.title AS parent_title "
        "FROM events e JOIN tasks t ON t.id = e.task_id "
        "LEFT JOIN tasks p ON p.id = t.parent_id "
        "LEFT JOIN users u ON u.id = e.actor_id WHERE e.id = ?",
        (event_id,),
    ).fetchone()
    return row


# --- the outbox rows ----------------------------------------------------------------------


def _write_rows(
    conn: sqlite3.Connection,
    event_id: int,
    recipients: Sequence[User],
    now: datetime,
    due: datetime,
    wait: datetime | None = None,
    comment: sqlite3.Row | None = None,
) -> None:
    """One pending row per recipient and outlet (TT-67: `delivery_outlets`; the caller
    owns the transaction); a chat Telegram refused (403) gets its `telegram` row
    recorded as not sent, until the person writes to the bot. A blocked Teams chat is
    not reachable, so it never gets a row (the person's Telegram does). A released
    fold's rows wait for its actor's timer (`wait`: a digest row due then, sent with the
    actor's other rows as one message); so does a `comment`'s row for a person and outlet
    whose rows from its writer hold its task's line (`_line_cap`)."""
    stamp = to_iso(now)
    for user in recipients:
        for outlet in delivery_outlets(conn, user):
            blocked = _bot_blocked_at(conn, user.id) if outlet == TELEGRAM else None
            if blocked is not None:
                conn.execute(
                    "INSERT OR IGNORE INTO notification_deliveries (event_id, user_id, outlet, "
                    "last_error, failed_at, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                    (
                        event_id,
                        user.id,
                        outlet,
                        f"chat blocked since {blocked}; not sent",
                        stamp,
                        stamp,
                    ),
                )
                continue
            cap = wait
            if cap is None and comment is not None:
                cap = _line_cap(conn, comment, user.id, outlet)
            conn.execute(
                "INSERT OR IGNORE INTO notification_deliveries "
                "(event_id, user_id, outlet, next_attempt_at, digest, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (event_id, user.id, outlet, to_iso(cap or due), int(cap is not None), stamp),
            )


def _bot_blocked_at(conn: sqlite3.Connection, user_id: int) -> str | None:
    """When Telegram refused the person's chat (403), None when it did not."""
    row = conn.execute("SELECT bot_blocked_at FROM users WHERE id = ?", (user_id,)).fetchone()
    return row["bot_blocked_at"] if row is not None else None


def _hears(conn: sqlite3.Connection, user: User) -> bool:
    """A row written for this person now would be live: a Teams one, or a Telegram one
    while their chat is not marked blocked."""
    return TEAMS in delivery_outlets(conn, user) or _bot_blocked_at(conn, user.id) is None


# --- the hold (TT-85): one timer per person, the rows that wait for it ----------------------


def _assigns_to(fold: Fold, user_id: int) -> bool:
    """The fold tells this person "Assigned to you" (`_created_line`, `_assignment_line`)."""
    return user_id in fold.added and (fold.created or not fold.removed)


# The latest row of one task from one actor waiting for the actor's timer, for one person on
# one outlet (its line, or a comment already waiting under it): when it is due.
_TASK_LINE_SQL = (
    "SELECT d.next_attempt_at FROM notification_deliveries d JOIN events e ON e.id = d.event_id "
    "WHERE d.digest = 1 AND d.user_id = ? AND d.outlet = ? AND e.task_id = ? "
    "AND e.actor_id IS ? AND d.attempts = 0 AND d.delivered_at IS NULL "
    "AND d.failed_at IS NULL ORDER BY d.event_id DESC LIMIT 1"
)


def _waits_with_its_line(conn: sqlite3.Connection, event: sqlite3.Row) -> bool:
    """A comment that may wait under its task's line for its writer's timer (the owner:
    "if only the comment did not fly to the team"): it names nobody but its writer, and
    the hold is on. Where it waits: `_line_cap`."""
    if event["type"] != "comment_added" or _no_hold():
        return False
    named = _named_in_comment(conn, _payload(event).get("comment_id"))
    return not named - {event["actor_id"]}


def _line_cap(
    conn: sqlite3.Connection, comment: sqlite3.Row, user_id: int, outlet: str
) -> datetime | None:
    """The comment's row for this person and outlet waits with its task's line: due when
    the task's latest waiting row from its writer is (the line it is written under, so it
    goes in that line's message, never before it), else None (at once)."""
    row = conn.execute(
        _TASK_LINE_SQL, (user_id, outlet, comment["task_id"], comment["actor_id"])
    ).fetchone()
    return _at(str(row[0])) if row is not None and row[0] is not None else None


def _queue_event(conn: sqlite3.Connection, event: sqlite3.Row, now: datetime) -> None:
    """The rows of one event told on its own (a comment, a mention, files); the stamp when
    nobody hears. A comment may wait under its task's line (`_waits_with_its_line`)."""
    recipients = resolve_recipients(conn, event)
    if not recipients:
        conn.execute("UPDATE events SET notified_at = ? WHERE id = ?", (to_iso(now), event["id"]))
        return
    comment = event if _waits_with_its_line(conn, event) else None
    _write_rows(conn, int(event["id"]), recipients, now, now + LOOP_GRACE, comment=comment)


def _held_events(
    conn: sqlite3.Connection,
    now: datetime,
    pair: tuple[int, int | None] | None = None,
    before: int | None = None,
) -> list[sqlite3.Row]:
    """The events still held, in id order: a held kind, no rows, no stamp, young enough
    for a timer the horizon still tells (HOLD_HORIZON + HOLD_CEILING), and no boundary
    after it by the same person on the same task (else a fold already took it). `pair` =
    one (task, person); `before`: only what came before that event (the comment, the
    mention or the files releasing them)."""
    limit = before if before is not None else _NO_LIMIT
    sql = (
        f"SELECT e.* FROM events e WHERE e.type IN {_HELD_SQL} AND e.notified_at IS NULL "
        "AND e.created_at >= ? AND e.id < ? "
        "AND NOT EXISTS (SELECT 1 FROM notification_deliveries d WHERE d.event_id = e.id) "
        f"AND e.id > ({_LAST_BOUNDARY_SQL})"
    )
    params: list[Any] = [to_iso(now - HOLD_HORIZON - HOLD_CEILING), limit, limit]
    if pair is not None:
        sql += " AND e.task_id = ? AND e.actor_id IS ?"
        params += [pair[0], pair[1]]
    return conn.execute(sql + " ORDER BY e.id", params).fetchall()


def _no_hold() -> bool:
    """HOLD_MINUTE is zero: each write's held changes are one fold, told at once."""
    return HOLD_MINUTE.total_seconds() <= 0


@dataclass
class _Timer:
    """One run of a person's timer: from the change that started it to their last change
    in it, with their held events in it (`_timers`)."""

    start: datetime
    last: datetime
    held: list[sqlite3.Row] = field(default_factory=list)

    @property
    def end(self) -> datetime:
        """A minute after the last change, or the ceiling after the start: the first."""
        return min(self.last + HOLD_MINUTE, self.ceiling)

    @property
    def ceiling(self) -> datetime:
        return self.start + HOLD_CEILING

    def takes(self, moment: datetime) -> bool:
        """A change at `moment` resets this timer (within a minute of its last change and
        the ceiling of its start); else it starts the next one."""
        return moment - self.last <= HOLD_MINUTE and moment - self.start <= HOLD_CEILING


# A person's rows released before their timer's end (`_release`) still waiting for it: the
# earliest one's `next_attempt_at` is that timer's ceiling. Only such a row is due after
# its write; a row the pass wrote, or made due (`_lists_due`), is due at its write or
# before, so it marks no timer, and one waiting past its ceiling still marks its timer
# (the pass at the ceiling must see where that timer started).
_WAITING_SQL = (
    "SELECT MIN(d.next_attempt_at) FROM notification_deliveries d "
    "JOIN events e ON e.id = d.event_id WHERE d.digest = 1 AND d.attempts = 0 "
    "AND d.delivered_at IS NULL AND d.failed_at IS NULL "
    "AND d.next_attempt_at > d.created_at AND e.actor_id IS ?"
)
# A person's changes from a moment on, told or not (each one moved their timer), in order.
_CHANGES_SQL = (
    f"SELECT created_at FROM events WHERE actor_id IS ? AND type IN {_HELD_SQL} "
    "AND created_at >= ? ORDER BY created_at, id"
)


def _timers(
    conn: sqlite3.Connection, actor_id: int | None, held: Sequence[sqlite3.Row]
) -> list[_Timer]:
    """One person's timers from the earliest not told yet, in order, each with its share
    of `held` (their held events). It started at their earliest held change, or at the
    ceiling of their rows still waiting less HOLD_CEILING, whichever is earlier; each of
    their changes since then resets it or, past it, starts the next one."""
    anchors = [_at(str(event["created_at"])) for event in held]
    waiting = conn.execute(_WAITING_SQL, (actor_id,)).fetchone()[0]
    if waiting is not None:
        anchors.append(_at(str(waiting)) - HOLD_CEILING)
    if not anchors:
        return []
    start = min(anchors)
    timers = [_Timer(start, start)]
    for (stamp,) in conn.execute(_CHANGES_SQL, (actor_id, to_iso(start))).fetchall():
        moment = _at(str(stamp))
        if timers[-1].takes(moment):
            timers[-1].last = max(timers[-1].last, moment)
        else:
            timers.append(_Timer(moment, moment))
    for event in held:
        _timer_of(timers, event).held.append(event)
    return timers


def _timer_of(timers: Sequence[_Timer], event: sqlite3.Row) -> _Timer:
    """The timer a change belongs to: the last one started at or before it."""
    moment = _at(str(event["created_at"]))
    return next((timer for timer in reversed(timers) if timer.start <= moment), timers[0])


def _per(events: Sequence[sqlite3.Row], key: str) -> dict[Any, list[sqlite3.Row]]:
    """The events per actor (`key` "actor_id") or per task ("task_id"), in order."""
    out: dict[Any, list[sqlite3.Row]] = {}
    for event in events:
        out.setdefault(event[key], []).append(event)
    return out


def _told_change(event: sqlite3.Row) -> bool:
    """A held change a fold tells (`fold_lines`): a create, an assignee change, a status, a
    deadline (read as `fold_of` reads it); a title, description, label or blocked_by edit
    is told to nobody."""
    kind = str(event["type"])
    if kind == "updated":
        return _deadline_change(_payload(event)) is not None
    return kind in ("created", "assigned", "status_changed")


def _runs(conn: sqlite3.Connection, events: Sequence[sqlite3.Row]) -> list[list[sqlite3.Row]]:
    """One person's held events on one task, in id order, cut into runs, each told as its
    own fold (`fold_of`: consecutive events): a run ends where another person's told
    change on the task (`_told_change`) has an id between two of theirs (TT-86a: Alice's
    "Working on it" and "Not Started" around Bob's "Stuck" are two lines, never a net
    nothing). A silent edit, a comment, a mention or a change on another task between
    them breaks nothing: Done, Bob's description, Undo is still nothing."""
    if len(events) < 2:
        return [list(events)] if events else []
    others = [
        int(row["id"])
        for row in conn.execute(
            "SELECT id, type, payload FROM events WHERE task_id = ? AND actor_id IS NOT ? "
            f"AND type IN {_HELD_SQL} AND id > ? AND id < ? ORDER BY id",
            (events[0]["task_id"], events[0]["actor_id"], events[0]["id"], events[-1]["id"]),
        )
        if _told_change(row)
    ]
    runs = [[events[0]]]
    for before, event in pairwise(events):
        if any(int(before["id"]) < other < int(event["id"]) for other in others):
            runs.append([])
        runs[-1].append(event)
    return runs


def _release_fold(
    conn: sqlite3.Connection,
    members: Sequence[sqlite3.Row],
    now: datetime,
    due: datetime,
    wait: datetime | None,
) -> list[int]:
    """One person's held events on one task as their runs (`_runs`), in id order: each
    run's fold its rows on its last event, its carrier (`wait`: they wait for the actor's
    timer, due then); a run nobody hears is stamped. Returns the carriers with rows."""
    carriers: list[int] = []
    for run in _runs(conn, members):
        fold = fold_of(run)
        recipients = fold_recipients(conn, fold)
        if not recipients:
            conn.executemany(
                "UPDATE events SET notified_at = ? WHERE id = ?",
                [(to_iso(now), member["id"]) for member in run],
            )
            continue
        _write_rows(conn, int(fold.last["id"]), recipients, now, due, wait)
        carriers.append(int(fold.last["id"]))
    return carriers


def _release(
    conn: sqlite3.Connection,
    now: datetime,
    due: datetime,
    pair: tuple[int, int | None],
    before: int | None = None,
) -> list[int]:
    """Tell one person's held changes on one task now, as their runs' folds, ahead of what
    comes next there (a comment, a mention or files of theirs, `queue_deliveries`;
    `close_window`; with no hold, every write's own). With the hold on the rows wait for
    the person's timer, due at its ceiling and made due at its end (`_lists_due`); else
    they are due at `due`. A timer past the horizon is never told. The caller owns the
    transaction; a fold that raises fails its write. Returns the carriers."""
    held = _held_events(conn, now, pair, before)
    if not held:
        return []
    if _no_hold():
        return _release_fold(conn, held, now, due, None)
    actor_id = pair[1]
    mine = {
        int(event["id"]): event
        for event in _held_events(conn, now)
        if event["actor_id"] == actor_id
    }
    # the comment just written is their boundary: the read above no longer finds them
    mine.update((int(event["id"]), event) for event in held)
    ordered = [mine[event_id] for event_id in sorted(mine)]
    timer = _timer_of(_timers(conn, actor_id, ordered), held[-1])
    if timer.end < now - HOLD_HORIZON:
        return []
    return _release_fold(conn, held, now, due, timer.ceiling)


# The failed folds whose traceback the log has, as (task, person, last event id).
_TRACED_FOLDS: set[tuple[int, int | None, int]] = set()


def _release_contained(
    conn: sqlite3.Connection,
    task_id: int,
    actor_id: int | None,
    members: Sequence[sqlite3.Row],
    now: datetime,
) -> list[int]:
    """The loop's release of one person's folds on one task (their runs) inside a
    savepoint (TT-73): one that raises is rolled back whole, logged with its ids (its
    traceback once per last event, `_TRACED_FOLDS`, then a line per pass) and skipped, so
    the other folds and the pass's retries still go; it stays held and is tried again at
    the next pass, until the horizon drops it."""
    conn.execute("SAVEPOINT release_fold")
    try:
        return _release_fold(conn, members, now, now, now)
    except Exception as exc:
        conn.execute("ROLLBACK TO release_fold")
        traced = (task_id, actor_id, int(members[-1]["id"]))
        if traced in _TRACED_FOLDS:
            log.error(
                "the hold: the fold of task #%d by user #%s failed again (%s); skipped, held "
                "for the next pass",
                task_id,
                actor_id,
                type(exc).__name__,
            )
        else:
            _TRACED_FOLDS.add(traced)
            log.exception(
                "the hold: the fold of task #%d by user #%s failed; skipped, held for the next "
                "pass",
                task_id,
                actor_id,
            )
        return []
    finally:
        conn.execute("RELEASE release_fold")


def release_held(conn: sqlite3.Connection, now: datetime | None = None) -> list[int]:
    """The loop's half of the hold: each person's timer that ended has its held changes
    told, a fold per task and run whose rows are due now; they go with the timer's rows
    released before its end (`_lists_due`), one message per person and outlet. Returns the
    carriers. A timer that ended more than HOLD_HORIZON ago is never told. With no hold
    every write told its own changes: an event without rows then is one no write queued
    (from before the outbox, migration 14), never sent."""
    moment = _moment(now)
    if _no_hold() or not _held_events(conn, moment):
        return []
    carriers: list[int] = []
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        for actor_id, held in _per(_held_events(conn, moment), "actor_id").items():
            for timer in _timers(conn, actor_id, held):
                if not timer.held or moment < timer.end or timer.end < moment - HOLD_HORIZON:
                    continue
                for task_id, members in _per(timer.held, "task_id").items():
                    carriers += _release_contained(conn, task_id, actor_id, members, moment)
    return carriers


def close_window(
    conn: sqlite3.Connection, task_id: int, actor_id: int | None, now: datetime | None = None
) -> list[int]:
    """Release one person's held changes on one task now, as their folds, as the write of a
    comment releases its writer's (`queue_deliveries`); with the hold on, the rows wait for
    the person's timer. TT-38a: a status's delete calls it for every task it sweeps
    before it writes the task's stamped `status_changed`, which is a boundary: without it
    the admin's own held changes on that task would never be told. The caller owns the
    transaction and dispatches the carriers returned after the commit."""
    moment = _moment(now)
    return _release(conn, moment, moment + LOOP_GRACE, (task_id, actor_id))


def write_recipients(conn: sqlite3.Connection, event_ids: Sequence[int]) -> list[int]:
    """Who a write's notifications reach, by user id (what an agent is told it
    `notifies`): the rows it queued (a comment, a mention; with no hold, everything),
    and for its held changes the people their task's folds in the person's timer reach
    if the timer ended now (the rows come at its end). A chat marked blocked is left
    out, as its rows are (TT-67: a person whose Teams chat would get a row still
    hears)."""
    ids = list(event_ids)
    if not ids:
        return []
    marks = ", ".join("?" for _ in ids)
    rows = conn.execute(
        "SELECT DISTINCT user_id FROM notification_deliveries "
        f"WHERE event_id IN ({marks}) AND last_error IS NULL",
        ids,
    ).fetchall()
    heard = {int(row[0]) for row in rows}
    pairs: list[tuple[int, int | None]] = []
    for event_id in ids:
        event = conn.execute("SELECT * FROM events WHERE id = ?", (event_id,)).fetchone()
        if event is None or event["type"] not in HELD_TYPES or event["notified_at"] is not None:
            continue
        pair = (int(event["task_id"]), event["actor_id"])
        if pair not in pairs and not _has_rows(conn, event_id):
            pairs.append(pair)
    moment = _moment(None)
    for task_id, actor_id in pairs:
        held = _held_events(conn, moment, (task_id, actor_id))
        if not held:
            continue
        if not _no_hold():
            mine = [event for event in _held_events(conn, moment) if event["actor_id"] == actor_id]
            timer = _timer_of(_timers(conn, actor_id, mine), held[-1])
            held = [event for event in timer.held if int(event["task_id"]) == task_id]
        for run in _runs(conn, held):
            for user in fold_recipients(conn, fold_of(run)):
                if _hears(conn, user):
                    heard.add(user.id)
    return sorted(heard)


def queue_deliveries(
    conn: sqlite3.Connection, event_ids: Sequence[int], now: datetime | None = None
) -> None:
    """The outbox rows of freshly emitted events, INSIDE the write's transaction.

    A held kind waits for its person's timer (no rows yet; the loop tells it). A
    comment, a mention or files sent (TT-20a) are told at once, with the recipients
    as they are right after the change, but a comment may wait under its task's line
    (`_waits_with_its_line`); the same person's held changes on the task are released
    first, as their runs' folds, rows waiting for their timer (`_release`). A silent kind (a
    file deleted) is stamped and releases nothing. With no hold each write's held
    changes fold on their own and get their rows here too."""
    moment = _moment(now)
    held_pairs: list[tuple[int, int | None]] = []
    for event_id in event_ids:
        event = conn.execute("SELECT * FROM events WHERE id = ?", (event_id,)).fetchone()
        if event is None or event["notified_at"] is not None:
            continue
        if event["type"] in SILENT_TYPES:
            # TT-20a: told to nobody; the person's held changes stay held.
            conn.execute(
                "UPDATE events SET notified_at = ? WHERE id = ?", (to_iso(moment), event_id)
            )
            continue
        pair = (int(event["task_id"]), event["actor_id"])
        if event["type"] in HELD_TYPES:
            if pair not in held_pairs:
                held_pairs.append(pair)
            continue
        _release(conn, moment, moment + LOOP_GRACE, pair, before=int(event_id))
        _queue_event(conn, event, moment)
    if _no_hold():
        for pair in held_pairs:
            _release(conn, moment, moment + LOOP_GRACE, pair)


def _fold_members(conn: sqlite3.Connection, carrier: sqlite3.Row) -> list[sqlite3.Row]:
    """A released fold's events: the carrier and the same person's held events on the
    task back to the previous boundary (`_LAST_BOUNDARY_SQL`), inside one timer's span
    (HOLD_CEILING: never a timer the horizon dropped)."""
    task_id = int(carrier["task_id"])
    actor_id = carrier["actor_id"]
    carrier_id = int(carrier["id"])
    horizon = to_iso(_at(str(carrier["created_at"])) - HOLD_CEILING)
    rows: list[sqlite3.Row] = conn.execute(
        f"SELECT * FROM events e WHERE e.task_id = ? AND e.actor_id IS ? AND e.type IN {_HELD_SQL} "
        f"AND e.id <= ? AND e.created_at >= ? AND e.id > ({_LAST_BOUNDARY_SQL}) ORDER BY e.id",
        (task_id, actor_id, carrier_id, horizon, carrier_id),
    ).fetchall()
    return rows


def _has_rows(conn: sqlite3.Connection, event_id: int) -> bool:
    row = conn.execute(
        "SELECT 1 FROM notification_deliveries WHERE event_id = ? LIMIT 1", (event_id,)
    ).fetchone()
    return row is not None


def _describe(exc: Exception) -> str:
    """What went wrong, for the row and the log: never a token or a URL."""
    description = getattr(exc, "description", None)
    text = description if isinstance(description, str) else str(exc)
    status = getattr(exc, "status", None)
    head = type(exc).__name__ + (f" {status}" if isinstance(status, int) else "")
    return redact_bot_token(f"{head}: {text}" if text else head)[:_ERROR_MAX]


class NotARecipientError(ValueError):
    """The person left (not active any more, or no Telegram chat for a `telegram` row):
    a row of theirs is given up, never retried."""


def _failure_kind(exc: Exception) -> str:
    """`blocked` (403: the person blocked the bot), `unknown` (the request may have
    reached Telegram and only its answer was lost: never sent again, so a person may
    get nothing but never gets it twice), `permanent` (any other 4xx but 429, or a
    recipient with nowhere to send), else `transient` (could not connect, 5xx, 429).

    TT-67: a Teams error says which it is (app/teams/transport.py): 403
    `MessageWritesBlocked` -> `blocked`, a lost answer -> `unknown`, no connection,
    412 / 429 / 502 / 504 or another 5xx -> `transient`, another 4xx (a 403 without
    that sub-code too) -> `permanent`."""
    if isinstance(exc, TeamsError):
        if exc.blocked:
            return "blocked"
        if exc.maybe_sent:
            return "unknown"
        return "transient" if exc.transient else "permanent"
    status = getattr(exc, "status", None)
    if status == 403:
        return "blocked"
    if getattr(exc, "maybe_sent", False) is True:
        return "unknown"
    if isinstance(exc, ValueError):
        return "permanent"
    if isinstance(status, int) and 400 <= status < 500 and status != 429:
        return "permanent"
    return "transient"


def retry_delay(attempts: int) -> timedelta:
    """How long after the `attempts`-th failed attempt the next one waits."""
    return RETRY_DELAYS[min(attempts, len(RETRY_DELAYS)) - 1]


def _claim(
    conn: sqlite3.Connection, event_id: int, user_id: int, outlet: str, now: datetime
) -> bool:
    with conn:
        cur = conn.execute(
            "UPDATE notification_deliveries SET claimed_until = ? "
            "WHERE event_id = ? AND user_id = ? AND outlet = ? "
            "AND delivered_at IS NULL AND failed_at IS NULL "
            "AND (claimed_until IS NULL OR claimed_until < ?)",
            (to_iso(now + CLAIM_FOR), event_id, user_id, outlet, to_iso(now)),
        )
    return cur.rowcount == 1


def _record_success(
    conn: sqlite3.Connection, event_id: int, user_id: int, outlet: str, now: datetime
) -> None:
    with conn:
        conn.execute(
            "UPDATE notification_deliveries SET attempts = attempts + 1, last_attempt_at = ?, "
            "delivered_at = ?, next_attempt_at = NULL, claimed_until = NULL "
            "WHERE event_id = ? AND user_id = ? AND outlet = ?",
            (to_iso(now), to_iso(now), event_id, user_id, outlet),
        )


def _record_failure(
    conn: sqlite3.Connection,
    event_id: int,
    user_id: int,
    outlet: str,
    exc: Exception,
    now: datetime,
) -> bool:
    """The failed attempt written on its row (and a blocked chat's sweep); True when the
    row is given up, False when it waits for its retry."""
    kind = _failure_kind(exc)
    error = _describe(exc)
    stamp = to_iso(now)
    with conn:
        row = conn.execute(
            "SELECT attempts FROM notification_deliveries "
            "WHERE event_id = ? AND user_id = ? AND outlet = ?",
            (event_id, user_id, outlet),
        ).fetchone()
        attempts = (int(row["attempts"]) if row else 0) + 1
        gives_up = kind != "transient" or attempts >= MAX_ATTEMPTS
        next_at = None if gives_up else to_iso(now + retry_delay(attempts))
        # `unknown`: the row says so, for whoever reads the outbox (docs/OPERATIONS.md), and
        # names the outlet that may have delivered it (TT-67).
        conn.execute(
            "UPDATE notification_deliveries SET attempts = ?, last_attempt_at = ?, last_error = ?, "
            "next_attempt_at = ?, failed_at = ?, claimed_until = NULL "
            "WHERE event_id = ? AND user_id = ? AND outlet = ?",
            (
                attempts,
                stamp,
                f"result unknown, not resent ({'Telegram' if outlet == TELEGRAM else 'Teams'} "
                f"may have delivered it): {error}"[:_ERROR_MAX]
                if kind == "unknown"
                else error,
                next_at,
                stamp if gives_up else None,
                event_id,
                user_id,
                outlet,
            ),
        )
        if kind == "blocked":
            # The chat is marked, and nothing more goes to it until the person writes to the
            # bot (TT-67: a Teams chat, until they connect it again). That outlet's rows only.
            if outlet == TELEGRAM:
                conn.execute(
                    "UPDATE users SET bot_blocked_at = ? WHERE id = ? AND bot_blocked_at IS NULL",
                    (stamp, user_id),
                )
            else:
                mark_blocked(conn, user_id, stamp)
            conn.execute(
                "UPDATE notification_deliveries SET failed_at = ?, next_attempt_at = NULL, "
                "last_error = coalesce(last_error, ?) "
                "WHERE user_id = ? AND outlet = ? AND delivered_at IS NULL AND failed_at IS NULL "
                "AND (claimed_until IS NULL OR claimed_until < ?)",
                (
                    stamp,
                    "chat blocked; not sent"
                    if outlet == TELEGRAM
                    else "Teams chat blocked; not sent",
                    user_id,
                    outlet,
                    stamp,
                ),
            )
    target = f"user #{user_id}" if outlet == TELEGRAM else f"user #{user_id} via {outlet}"
    if gives_up:
        log.warning(
            "notification of event #%d to %s: attempt %d failed, given up (%s): %s",
            event_id,
            target,
            attempts,
            kind,
            error,
        )
    else:
        log.warning(
            "notification of event #%d to %s: attempt %d of %d failed, next at %s: %s",
            event_id,
            target,
            attempts,
            MAX_ATTEMPTS,
            next_at,
            error,
        )
    return gives_up


def _text_for(
    conn: sqlite3.Connection,
    event: sqlite3.Row,
    user: User,
    public_url: str | None,
    now: datetime,
) -> str:
    """The message one recipient reads about one row's event (a fold's carrier: the
    whole fold)."""
    lang = user_lang(user)
    if event["type"] in HELD_TYPES:
        return format_fold(
            fold_of(_fold_members(conn, event)),
            str(event["task_title"]),
            event["actor_name"],
            recipient_id=user.id,
            public_url=public_url,
            parent_id=event["parent_id"],
            parent_title=event["parent_title"],
            lang=lang,
            names=name_labels(conn),
            today=now.date(),
        )
    comment_body = _comment_body(conn, event) if event["type"] == "comment_added" else None
    return format_message(
        event,
        str(event["task_title"]),
        event["actor_name"],
        recipient_id=user.id,
        comment_body=comment_body,
        public_url=public_url,
        parent_id=event["parent_id"],
        parent_title=event["parent_title"],
        lang=lang,
    )


# --- the list (TT-79): what a timer's message reads when it names several tasks ------------


@dataclass
class ListItem:
    """One task of a person's list (or a piece of it, cut by `list_parts`): its rows
    (carriers) in order, each with its lines (a fold's, a note's), and whether one tells
    the person "Assigned to you"."""

    task_id: int
    title: str
    rows: list[tuple[int, list[str]]]
    assigned: bool = False

    @property
    def lines(self) -> list[str]:
        return [line for _, lines in self.rows for line in lines]

    @property
    def row_ids(self) -> list[int]:
        return [row for row, _ in self.rows]


def list_items(
    conn: sqlite3.Connection,
    carriers: Sequence[sqlite3.Row],
    user: User,
    names: Mapping[int, str],
    now: datetime,
    by: str | None = None,
) -> list[ListItem]:
    """A list's tasks: each row's `fold_lines` in the person's language, without the
    "(by ...)" tail (the header names the actor; `by`: with it, as the ordinary message
    says it), a task's rows together, in the order of `_list_order`; a comment's row is
    its message's line without the "from ..." tail and the link, under the task's lines.
    The rows in the order of the changes (a fold's first event, a comment's own: a line
    released ahead of a comment, the comment, a later fold of the task). Composed from
    pending rows, before `_settle` stamps their members (a settled carrier would
    re-render as its last event alone)."""
    lang = user_lang(user)
    items: dict[int, ListItem] = {}
    members = {
        int(event["id"]): _fold_members(conn, event) if event["type"] in HELD_TYPES else [event]
        for event in carriers
    }

    def first_change(row: sqlite3.Row) -> int:
        return int((members[int(row["id"])] or [row])[0]["id"])

    for event in sorted(carriers, key=first_change):
        task_id = int(event["task_id"])
        title = str(event["task_title"])
        item = items.setdefault(task_id, ListItem(task_id, title, []))
        if event["type"] not in HELD_TYPES:
            body = _comment_body(conn, event) if event["type"] == "comment_added" else None
            line = format_message(
                event,
                title,
                None,
                recipient_id=user.id,
                comment_body=body,
                parent_id=event["parent_id"],
                parent_title=event["parent_title"],
                lang=lang,
            )
            item.rows.append((int(event["id"]), [line]))
            continue
        fold = fold_of(members[int(event["id"])])
        ref = _ref(task_id, title, event["parent_id"], event["parent_title"])
        lines = fold_lines(
            fold, ref, by, recipient_id=user.id, lang=lang, names=names, today=now.date()
        ) or [t(lang, "notification.updated", ref=ref)]
        item.rows.append((int(event["id"]), lines))
        item.assigned = item.assigned or _assigns_to(fold, user.id)
    return _list_order(list(items.values()))


def _list_order(items: Sequence[ListItem]) -> list[ListItem]:
    """The tasks that tell the person "Assigned to you" first, then the others, each in
    the order of its first change (`list_items`)."""
    return [item for item in items if item.assigned] + [item for item in items if not item.assigned]


def list_parts(
    items: Sequence[ListItem], room: int, size: Callable[[ListItem], int]
) -> list[list[ListItem]]:
    """A long list: consecutive parts of at most LIST_PART_TASKS tasks whose
    lines (`size` characters each task) fit `room`; every task named, in order. A task
    over the room (its line and many notes) is cut between its rows (`_pieces`): its first
    rows in one part, the rest in the next ones, the task named again (its own button);
    a row is never cut, so every row is in exactly one part."""
    parts: list[list[ListItem]] = []
    used = 0
    for item in (piece for whole in items for piece in _pieces(whole, room, size)):
        chars = size(item)
        if parts and len(parts[-1]) < LIST_PART_TASKS and used + chars <= room:
            parts[-1].append(item)
            used += chars
        else:
            parts.append([item])
            used = chars
    return parts


def _pieces(item: ListItem, room: int, size: Callable[[ListItem], int]) -> list[ListItem]:
    """A task over the room as consecutive pieces of whole rows, each as large as fits (a
    row alone over the room is a piece of its own); a task that fits is one piece."""
    if size(item) <= room or len(item.rows) <= 1:
        return [item]
    pieces: list[ListItem] = []
    for row in item.rows:
        grown = replace(pieces[-1], rows=[*pieces[-1].rows, row]) if pieces else None
        if grown is not None and size(grown) <= room:
            pieces[-1] = grown
        else:
            pieces.append(replace(item, rows=[row]))
    return pieces


def list_header(lang: str, name: str, count: int, part: int = 1, parts: int = 1) -> str:
    """`Ann changed 45 tasks (1/3):`, in `lang` and its plural form; one part: no
    `(1/1)`."""
    marker = f" ({part}/{parts})" if parts > 1 else ""
    return t(
        lang, f"notification.digest_{plural_form(lang, count)}", name=name, n=count, part=marker
    )


@dataclass(frozen=True)
class ListPart:
    """One message of a list: its text (the header, then each task's lines), one button
    per task, the rows it tells (they record its outcome together), and its header's
    numbers (the list's tasks, this part, the parts)."""

    text: str
    buttons: list[TaskButton]
    rows: list[int]
    numbers: tuple[int, int, int]


def list_message(
    conn: sqlite3.Connection,
    carriers: Sequence[sqlite3.Row],
    user: User,
    outlet: str,
    public_url: str | None,
    now: datetime,
    part_of: tuple[int, int, int] | None = None,
) -> list[ListPart]:
    """A person's list from one actor (the carriers' one) on one outlet, as its parts.
    The header names the actor as the board does. A `telegram` part's text carries each
    task's link line only where Telegram refuses its buttons (an http PUBLIC_URL: a
    local run); a `teams` card carries the links itself (app/teams/card.py). `part_of`:
    the numbers of the part these rows were when its send failed (`_RETRIED_PARTS`); as
    one part they keep its header."""
    lang = user_lang(user)
    names = name_labels(conn)
    items = list_items(conn, carriers, user, names, now)
    head = carriers[0]
    name = _label(names, head["actor_id"], head["actor_name"])
    link_lines = outlet == TELEGRAM and public_url is not None and not buttons_allowed(public_url)

    def lines_of(item: ListItem) -> list[str]:
        if link_lines and public_url is not None:
            return [*item.lines, task_link(public_url, item.task_id)]
        return item.lines

    most = sum(len(item.rows) for item in items)  # the parts never outnumber the rows
    widest = list_header(lang, name, len(items), most, most)
    if part_of is not None:
        widest = max(widest, list_header(lang, name, *part_of), key=len)
    parts = list_parts(
        items,
        LIST_PART_CHARS - len(widest),
        lambda item: sum(len(line) + 1 for line in lines_of(item)),
    )
    out: list[ListPart] = []
    for index, part in enumerate(parts, 1):
        numbers = (len(items), index, len(parts))
        if part_of is not None and len(parts) == 1:
            numbers = part_of
        lines = [list_header(lang, name, *numbers)]
        buttons: list[TaskButton] = []
        for item in part:
            if public_url is not None:
                title = _one_line(item.title, BUTTON_TITLE_MAX)
                url = task_link(public_url, item.task_id)
                buttons.append(TaskButton(item.task_id, title, url, len(lines)))
            lines += lines_of(item)
        rows = [row for item in part for row in item.row_ids]
        out.append(ListPart("\n".join(lines), buttons, rows, numbers))
    return out


def item_message(
    conn: sqlite3.Connection,
    carriers: Sequence[sqlite3.Row],
    user: User,
    public_url: str | None,
    now: datetime,
) -> str | None:
    """One task's rows from one actor as the ordinary message (the owner: "if 1, just the
    item"): its folds' lines as the single message says them (their "(by ...)" tail), the
    actor's notes on the task under them in the order written, then the task's link
    (`public_url`: a Telegram text's, as `_text_for`). None when the rows name several
    tasks, or when the text would not fit one part (LIST_PART_CHARS): the list cuts it."""
    items = list_items(conn, carriers, user, name_labels(conn), now, by=carriers[0]["actor_name"])
    if len(items) != 1:
        return None
    lines = items[0].lines
    if public_url is not None:
        lines = [*lines, task_link(public_url, items[0].task_id)]
    text = "\n".join(lines)
    return text if len(text) <= LIST_PART_CHARS else None


def _outlet_notifier(notifier: Notifier, outlet: str) -> OutletNotifier:
    """The notifier of a row that is not Telegram's (TT-67): one that knows the outlet
    (`OutletRouter`, `LogNotifier`), else `OutletOffError` (Teams is off here now).
    TT-73: a `teams` row while Teams is off in this process is refused whatever the
    notifier claims (the `LogNotifier` of a local run names every outlet), so a
    leftover row is given up, never "delivered" to the log."""
    if outlet == TEAMS and not teams_available():
        raise OutletOffError(f"{outlet} is off on this server; not sent")
    if isinstance(notifier, OutletNotifier) and outlet in notifier.outlets:
        return notifier
    raise OutletOffError(f"{outlet} is off on this server; not sent")


def _attempt(
    conn: sqlite3.Connection,
    event: sqlite3.Row,
    user_id: int,
    outlet: str,
    notifier: Notifier,
    public_url: str | None,
    now: datetime,
) -> None:
    """One claimed send of one row; the outcome is written back to it. A `telegram` row
    goes as it always did (the text with its link line, the link for the button); a
    `teams` row (TT-67) gets the text without the link line: the card carries the link."""
    if not _claim(conn, int(event["id"]), user_id, outlet, now):
        return  # delivered, given up, or another sender holds it right now
    _send_claimed(conn, event, user_id, outlet, notifier, public_url, now)


def _recipient(conn: sqlite3.Connection, user_id: int, outlet: str) -> User | None:
    """The person a claimed row goes to; None when they left (not active any more, or no
    Telegram chat for a `telegram` row)."""
    user = get_user(conn, user_id)
    if user is None or not user.is_active or (outlet == TELEGRAM and user.telegram_id is None):
        return None
    return user


def _send_claimed(
    conn: sqlite3.Connection,
    event: sqlite3.Row,
    user_id: int,
    outlet: str,
    notifier: Notifier,
    public_url: str | None,
    now: datetime,
) -> None:
    """`_attempt`'s send of a row already claimed: its message, the outcome written back.
    A text that raises is the row's failure as a send's is (never out of the pass)."""
    event_id = int(event["id"])
    user = _recipient(conn, user_id, outlet)
    if user is None:
        _record_failure(conn, event_id, user_id, outlet, NotARecipientError(), now)
        return
    url = task_link(public_url, int(event["task_id"])) if public_url else None
    try:
        if outlet == TELEGRAM:
            notifier.send(user, _text_for(conn, event, user, public_url, now), url)
        else:
            text = _text_for(conn, event, user, None, now)
            _outlet_notifier(notifier, outlet).send(user, text, url, outlet=outlet)
    except Exception as exc:
        _record_failure(conn, event_id, user_id, outlet, exc, now)
        return
    _record_success(conn, event_id, user_id, outlet, now)


def _send_list(
    notifier: Notifier, user: User, text: str, buttons: Sequence[TaskButton], outlet: str
) -> None:
    """One part of a list through the outbox's notifier, to the row's outlet (TT-79)."""
    if outlet == TELEGRAM:
        _list_to(notifier, user, text, buttons)
        return
    target = _outlet_notifier(notifier, outlet)
    if isinstance(target, ListNotifier):
        target.send_list(user, text, buttons, outlet=outlet)
    else:
        target.send(user, text, None, outlet=outlet)


def _unclaim(conn: sqlite3.Connection, event_ids: Sequence[int], user_id: int, outlet: str) -> None:
    with conn:
        conn.executemany(
            "UPDATE notification_deliveries SET claimed_until = NULL "
            "WHERE event_id = ? AND user_id = ? AND outlet = ?",
            [(event_id, user_id, outlet) for event_id in event_ids],
        )


# A list's part whose send failed for now, by (person, outlet, its rows): its header's
# numbers, so its retry keeps "(n/N)" (the later parts never wait for it). In memory, the
# oldest dropped past RETRIED_PARTS_KEPT: after a restart a retried part reads as a list.
_RETRIED_PARTS: dict[tuple[int, str, tuple[int, ...]], tuple[int, int, int]] = {}
RETRIED_PARTS_KEPT = 256


def _part_key(user_id: int, outlet: str, rows: Iterable[int]) -> tuple[int, str, tuple[int, ...]]:
    """The same on every attempt of a part: its rows sorted (a part lists them in the list's
    order, "Assigned to you" first; they come due in the outbox's)."""
    return (user_id, outlet, tuple(sorted(rows)))


def _retry_part(key: tuple[int, str, tuple[int, ...]], numbers: tuple[int, int, int]) -> None:
    if numbers[2] > 1:
        _RETRIED_PARTS[key] = numbers
        while len(_RETRIED_PARTS) > RETRIED_PARTS_KEPT:
            _RETRIED_PARTS.pop(next(iter(_RETRIED_PARTS)))


def _attempt_list(
    conn: sqlite3.Connection,
    event_ids: Sequence[int],
    user_id: int,
    outlet: str,
    notifier: Notifier,
    public_url: str | None,
    now: datetime,
) -> None:
    """One person's due rows from one actor's timer on one outlet, as one message: the
    rows claimed, then the list's parts sent in order, each part's rows recording the
    outcome together, with one `now`, as one row does (transient: retried together at
    their next due pass, as the part they were, `_RETRIED_PARTS`, the later parts sent
    meanwhile; blocked or result unknown: given up, never resent; a text that raises:
    every claimed row's failure). A blocked chat leaves the later parts unsent, given up
    with the person's other rows. One row is the ordinary message (`_send_claimed`); the
    rows of one task are it too, the actor's notes under the fold (`item_message`), all
    recording one outcome."""
    claimed: list[sqlite3.Row] = []
    for event_id in event_ids:
        event = _event_row(conn, event_id)
        if event is not None and _claim(conn, event_id, user_id, outlet, now):
            claimed.append(event)
    key = _part_key(user_id, outlet, (int(event["id"]) for event in claimed))
    part_of = _RETRIED_PARTS.pop(key, None)
    if len(claimed) <= 1 and part_of is None:
        for event in claimed:
            _send_claimed(conn, event, user_id, outlet, notifier, public_url, now)
        return
    user = _recipient(conn, user_id, outlet)
    if user is None:
        for event in claimed:
            _record_failure(conn, int(event["id"]), user_id, outlet, NotARecipientError(), now)
        return
    parts: list[ListPart] = []
    item = None
    try:
        if part_of is None:  # a retried part is never the one-task message
            link = public_url if outlet == TELEGRAM else None
            item = item_message(conn, claimed, user, link, now)
        if item is None:
            parts = list_message(conn, claimed, user, outlet, public_url, now, part_of)
    except Exception as exc:  # a text that raises fails every claimed row, as a send does
        for event in claimed:
            _record_failure(conn, int(event["id"]), user_id, outlet, exc, now)
        return
    if item is not None:
        rows = [int(event["id"]) for event in claimed]
        url = task_link(public_url, int(claimed[0]["task_id"])) if public_url else None
        try:
            if outlet == TELEGRAM:
                notifier.send(user, item, url)
            else:
                _outlet_notifier(notifier, outlet).send(user, item, url, outlet=outlet)
        except Exception as exc:
            for event_id in rows:
                _record_failure(conn, event_id, user_id, outlet, exc, now)
            return
        for event_id in rows:
            _record_success(conn, event_id, user_id, outlet, now)
        return
    for index, part in enumerate(parts):
        try:
            _send_list(notifier, user, part.text, part.buttons, outlet)
        except Exception as exc:
            blocked = _failure_kind(exc) == "blocked"
            if blocked:  # released first, so the refusal gives them up with the others
                later = [row for rest in parts[index + 1 :] for row in rest.rows]
                _unclaim(conn, later, user_id, outlet)
            given_up = [
                _record_failure(conn, event_id, user_id, outlet, exc, now) for event_id in part.rows
            ]
            if blocked:
                return
            if not any(given_up):
                _retry_part(_part_key(user_id, outlet, part.rows), part.numbers)
            continue
        for event_id in part.rows:
            _record_success(conn, event_id, user_id, outlet, now)


def _lists_due(conn: sqlite3.Connection, now: datetime) -> None:
    """The rows released before their actor's timer ended (`_release`: a line ahead of a
    comment, files or `close_window`, a note under it) are due once that timer has ended
    (`_timers`): their `next_attempt_at` becomes their write's moment, due and no longer
    marking where the timer started (`_WAITING_SQL`); a timer still running keeps them
    waiting, its ceiling at the latest (their `next_attempt_at`)."""
    actors = conn.execute(
        "SELECT DISTINCT e.actor_id FROM notification_deliveries d "
        "JOIN events e ON e.id = d.event_id WHERE d.digest = 1 AND d.attempts = 0 "
        "AND d.delivered_at IS NULL AND d.failed_at IS NULL "
        "AND d.next_attempt_at > d.created_at"
    ).fetchall()
    if not actors:
        return
    held = _per(_held_events(conn, now), "actor_id")
    for (actor_id,) in actors:
        timers = _timers(conn, actor_id, held.get(actor_id, []))
        ended = [timer for timer in timers if now >= timer.end]
        if not ended:
            continue
        with conn:
            conn.execute(
                "UPDATE notification_deliveries SET next_attempt_at = created_at "
                "WHERE digest = 1 AND attempts = 0 AND delivered_at IS NULL "
                "AND failed_at IS NULL AND next_attempt_at > created_at "
                "AND next_attempt_at <= ? "
                "AND event_id IN (SELECT id FROM events WHERE actor_id IS ?)",
                (to_iso(ended[-1].ceiling), actor_id),
            )


# One person's due rows from one actor on one outlet, whole (never cut by RETRY_BATCH), in
# the order they were written (`list_items` reads them in the order of the changes).
_DUE_LIST_SQL = (
    "SELECT d.event_id FROM notification_deliveries d JOIN events e ON e.id = d.event_id "
    "WHERE d.digest = 1 AND d.user_id = ? AND d.outlet = ? AND e.actor_id IS ? "
    "AND d.delivered_at IS NULL AND d.failed_at IS NULL AND d.next_attempt_at <= ? "
    "AND (d.claimed_until IS NULL OR d.claimed_until < ?) ORDER BY d.rowid"
)


def _settle(conn: sqlite3.Connection, event_id: int, now: datetime) -> None:
    """Stamp `notified_at` once every recipient of the event got it; a fold's carrier
    stamps the events folded into it too (their news went out with it)."""
    stamp = to_iso(now)
    with conn:
        cur = conn.execute(
            "UPDATE events SET notified_at = ? WHERE id = ? AND notified_at IS NULL "
            "AND EXISTS (SELECT 1 FROM notification_deliveries d WHERE d.event_id = events.id) "
            "AND NOT EXISTS (SELECT 1 FROM notification_deliveries d "
            "WHERE d.event_id = events.id AND d.delivered_at IS NULL)",
            (stamp, event_id),
        )
        if cur.rowcount != 1:
            return
        carrier = conn.execute("SELECT * FROM events WHERE id = ?", (event_id,)).fetchone()
        if carrier["type"] in HELD_TYPES:
            conn.executemany(
                "UPDATE events SET notified_at = ? WHERE id = ? AND notified_at IS NULL",
                [(stamp, member["id"]) for member in _fold_members(conn, carrier)],
            )


def _pending_rows(
    conn: sqlite3.Connection, event_id: int, listed: bool = True
) -> list[tuple[int, str]]:
    """The event's rows still to send, as (person, outlet), in the order written; without
    `listed`, not the ones waiting for their actor's timer (they go with it)."""
    rows = conn.execute(
        "SELECT user_id, outlet FROM notification_deliveries WHERE event_id = ? "
        "AND delivered_at IS NULL AND failed_at IS NULL AND (? OR digest = 0) ORDER BY rowid",
        (event_id, int(listed)),
    ).fetchall()
    return [(int(row[0]), str(row[1])) for row in rows]


def _closed_by(
    conn: sqlite3.Connection, event: sqlite3.Row
) -> list[tuple[int, list[tuple[int, str]]]]:
    """What a comment, a mention or files sent go after, in their own write: the same
    person's earlier changes on the task released and never tried yet (a line waiting
    for their timer too, sent alone), and a comment of theirs there waiting with its line.
    Each such event with its pending rows, in order, so the messages keep the order of
    the changes; a person and outlet whose row of this event waits for the timer keep
    theirs waiting: the line and the comment go together."""
    earlier = conn.execute(
        "SELECT DISTINCT d.event_id FROM notification_deliveries d "
        "JOIN events e ON e.id = d.event_id "
        "WHERE e.task_id = ? AND e.actor_id IS ? AND e.id < ? "
        f"AND (e.type IN {_HELD_SQL} OR d.digest = 1) "
        "AND d.delivered_at IS NULL AND d.failed_at IS NULL AND d.attempts = 0 "
        "ORDER BY d.event_id",
        (event["task_id"], event["actor_id"], event["id"]),
    ).fetchall()
    waiting = set(_pending_rows(conn, int(event["id"]))) - set(
        _pending_rows(conn, int(event["id"]), listed=False)
    )
    out: list[tuple[int, list[tuple[int, str]]]] = []
    for row in earlier:
        pending = [pair for pair in _pending_rows(conn, int(row[0])) if pair not in waiting]
        if pending:
            out.append((int(row[0]), pending))
    return out


def _deliver(
    conn: sqlite3.Connection,
    event_id: int,
    notifier: Notifier,
    public_url: str | None,
    rows: Sequence[tuple[int, str]] | None = None,
) -> None:
    """The event's pending rows tried now, whatever their backoff says (`rows`: these
    persons and outlets; without, every one not in a list), then its stamp if complete."""
    event = _event_row(conn, event_id)
    if event is None or event["notified_at"] is not None:
        return
    for user_id, outlet in _pending_rows(conn, event_id, listed=False) if rows is None else rows:
        _attempt(conn, event, user_id, outlet, notifier, public_url, _moment(None))
    _settle(conn, event_id, _moment(None))


def dispatch_events(
    db_path: Path, event_ids: list[int], notifier: Notifier, public_url: str | None = None
) -> None:
    """Deliver the pending rows of these committed events now; stamp what is complete.

    Runs after the write (a BackgroundTask, the bot's action) on its own
    connection. A held change without rows is left to its person's timer (with no
    hold it is folded and queued here); a comment or a mention without rows yet
    (emitted by code that queued nothing) gets them first, and the fold it released
    goes before it (`_closed_by`). Every pending row is tried whatever its backoff
    says: this is the delivery right after a change, or an explicit re-dispatch; the
    loop keeps to the backoff. A row waiting for its actor's timer is not: it goes
    with the timer's message. A failing send is recorded on its row and never stops
    the other recipients; a delivered row is never sent again, and a row another
    sender holds is left to it.
    """
    if not event_ids:
        return
    conn = connect(db_path)
    try:
        for event_id in event_ids:
            event = _event_row(conn, event_id)
            if event is None or event["notified_at"] is not None:
                continue
            held = event["type"] in HELD_TYPES
            if not _has_rows(conn, event_id):
                if held and not _no_hold():
                    continue  # held for its person's timer, or folded into a later event
                with conn:
                    conn.execute("BEGIN IMMEDIATE")
                    if not _has_rows(conn, event_id):
                        queue_deliveries(conn, [event_id])
            if not held:
                for earlier, rows in _closed_by(conn, event):
                    _deliver(conn, earlier, notifier, public_url, rows)
            _deliver(conn, event_id, notifier, public_url)
    finally:
        conn.close()


def _repeat_pass(
    conn: sqlite3.Connection, moment: datetime, notifier: Notifier, public_url: str | None
) -> None:
    """TT-75: next week's copies of the settled Dones (app/repeats.py `spawn_settled`: one
    transaction per copy, a failed one logged and left for the next pass). With no hold
    their messages go here, as a write's dispatch would send them; with it they are the
    closer's held changes, told at their timer's end. Never stops the pass: whatever
    raises is logged and the retries go on."""
    from app.repeats import spawn_settled  # late: app/repeats.py imports app.tasks -> here

    try:
        for event_id in spawn_settled(conn, moment):
            _deliver(conn, event_id, notifier, public_url)
    except Exception:
        log.exception("repeats: the pass's copies failed; the retries go on")


def retry_due_deliveries(
    db_path: Path,
    notifier: Notifier,
    public_url: str | None = None,
    now: datetime | None = None,
    limit: int = RETRY_BATCH,
) -> int:
    """One pass of the delivery loop: the timers that ended get their held changes'
    rows (`release_held`), the settled Dones of Repeating tasks get next week's copies
    (TT-75, app/repeats.py: contained, a failure never stops the retries; with no hold
    the copies' messages go here), the rows released early for a timer that ended are
    due (`_lists_due`), then every pending row whose time has come (`next_attempt_at`
    reached, nobody holding it) is tried, the longest waiting first; a digest row
    brings its person's whole message from that actor (`_attempt_list`, never cut by
    `limit`). Returns how many rows were tried."""
    moment = _moment(now)
    stamp = to_iso(moment)
    conn = connect(db_path)
    try:
        release_held(conn, moment)
        _repeat_pass(conn, moment, notifier, public_url)
        _lists_due(conn, moment)
        due = conn.execute(
            "SELECT d.event_id, d.user_id, d.outlet, d.digest, e.actor_id "
            "FROM notification_deliveries d LEFT JOIN events e ON e.id = d.event_id "
            "WHERE d.delivered_at IS NULL AND d.failed_at IS NULL AND d.next_attempt_at <= ? "
            "AND (d.claimed_until IS NULL OR d.claimed_until < ?) "
            "ORDER BY d.next_attempt_at, d.event_id, d.user_id, d.outlet LIMIT ?",
            (stamp, stamp, limit),
        ).fetchall()
        events: dict[int, sqlite3.Row | None] = {}
        touched: dict[int, None] = {}  # the events to settle, in the order tried
        lists: set[tuple[int, str, object]] = set()
        tried = 0
        for row in due:
            event_id, user_id, outlet = int(row["event_id"]), int(row["user_id"]), row["outlet"]
            if row["digest"]:
                key = (user_id, str(outlet), row["actor_id"])
                if key in lists:
                    continue  # tried with its list
                lists.add(key)
                members = [
                    int(member[0])
                    for member in conn.execute(_DUE_LIST_SQL, (*key, stamp, stamp)).fetchall()
                ]
                touched.update(dict.fromkeys(members))
                tried += len(members)
                _attempt_list(conn, members, user_id, str(outlet), notifier, public_url, moment)
                continue
            tried += 1
            touched[event_id] = None
            if event_id not in events:
                events[event_id] = _event_row(conn, event_id)
            event = events[event_id]
            if event is not None:
                _attempt(conn, event, user_id, str(outlet), notifier, public_url, moment)
        for event_id in touched:
            _settle(conn, event_id, moment)
        return tried
    finally:
        conn.close()


# The exception types of a failed retry pass whose traceback the log has.
_TRACED_PASSES: set[type[BaseException]] = set()


async def delivery_loop(
    db_path: Path, notifier: Callable[[], Notifier], public_url: str | None = None
) -> None:
    """Started by the app lifespan next to the nightly backup; cancelled at shutdown.
    `notifier` is asked at every pass (the bot swaps the app's notifier in). A pass that
    raises never stops the loop: its traceback is logged once per exception type
    (`_TRACED_PASSES`), then a line per pass, every text through `redact_bot_token`."""
    while True:
        await asyncio.sleep(DELIVERY_TICK_SECONDS)
        try:
            await asyncio.to_thread(retry_due_deliveries, db_path, notifier(), public_url)
        except Exception as exc:
            if type(exc) in _TRACED_PASSES:
                log.error("the notification retry pass failed again: %s", _describe(exc))
            else:
                _TRACED_PASSES.add(type(exc))
                trace = redact_bot_token("".join(traceback.format_exception(exc)).rstrip())
                log.error("the notification retry pass failed:\n%s", trace)
