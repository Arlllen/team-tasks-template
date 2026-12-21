"""The admin acts on people (TT-68) and their trail (`admin_events`, migration 18).

One service for every door: the routes of app/api/admin.py (an admin's api token or
website session: the CLI's `tasks people / allow / approve / role / remove`) and the
bot's /allow and /approve (app/bot/handlers/admin.py). scripts/admin.py stays the ssh
path and writes no trail (it has no actor).

- Each act is ONE `BEGIN IMMEDIATE` transaction: the allowlist INSERT / DELETE, the
  users UPDATE or INSERT and the act's `admin_events` row together (so it does not call
  app/allowlist.py `add_entry` or app/bot/access.py `set_state`, which commit on their
  own). An act that changes nothing writes nothing, and no row.
- The trail row names the acting admin (`actor_id`), never an agent: the person is the
  token's owner, as for every other write (docs/DECISIONS.md, Agent kit, CLI and MCP).
- Each act returns what the answer says and whom to tell: only a person who gets in
  (let in at an allow because they were waiting, or approved) hears anything, the
  `access.approved` message, which the door sends after the commit.
- One log line per act, a phone masked in it (`mask_phone`), as in every answer: phones
  and Telegram ids never leave through this module's projections.

TT-82: `notifications` reads the outbox (`notification_deliveries`) for an admin, the
bot's last days per person and per Kyiv day; nothing written.
"""

from __future__ import annotations

import json
import logging
import sqlite3
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any

from app import clock
from app.allowlist import parse_entry
from app.avatars import forget_avatar
from app.backup import _in_read_snapshot
from app.bot.access import find_user_by_username
from app.bot.client import redact_bot_token
from app.config import Settings, normalize_username
from app.db import now_iso
from app.errors import ApiError, bad_request
from app.search import day_start
from app.statuses import open_sql
from app.users import NAME_RULE, ROLES, User, clean_name, get_user, get_user_by_phone

log = logging.getLogger(__name__)

EVENT_TYPES: tuple[str, ...] = (
    "allowed",
    "approved",
    "role_changed",
    "removed",
    "attached",
    "team_page",  # TT-107: a save of the team page (app/team.py)
)
ENTRY_RULE = "entry: @username, or a phone with + (E.164)"
LOG_LIMIT = 50  # GET /api/admin/log's and /notifications' page when `limit` is left out
LOG_LIMIT_MAX = 200
NOTIFY_DAYS = 7  # GET /api/admin/notifications's Kyiv days when `days` is left out
NOTIFY_DAYS_MAX = 30
ERROR_SHOWN = 120  # characters of a row's `last_error` the answer shows


# --- the projections (no phone, no Telegram id) -------------------------------------------


def mask_phone(value: str) -> str:
    """A phone as an answer shows it: its first four and last four characters,
    `+380671234567` -> `+380*****4567` (a short one keeps two of each end)."""
    keep = 4 if len(value) >= 11 else 2
    return value[:keep] + "*" * max(len(value) - 2 * keep, 1) + value[-keep:]


def entry_text(kind: str, value: str) -> str:
    """An allowlist entry as an answer names it: `@name`, or the phone masked."""
    return f"@{value}" if kind == "username" else mask_phone(value)


# Whether the person's username or phone is on the allowlist (`u` is the users table).
_ALLOWLISTED_SQL = (
    "EXISTS (SELECT 1 FROM allowlist a WHERE "
    "(a.kind = 'username' AND a.value = lower(u.username)) "
    "OR (a.kind = 'phone' AND a.value = u.phone))"
)
# TT-102: `ms_email`, the person's Microsoft account's email (null without one).
_PEOPLE_SQL = (
    f"SELECT u.*, {_ALLOWLISTED_SQL} AS allowlisted, m.email AS ms_email FROM users u "
    "LEFT JOIN microsoft_links m ON m.user_id = u.id"
)


def _person_json(row: sqlite3.Row) -> dict[str, Any]:
    in_bot = row["telegram_id"] is not None
    signs_in = in_bot or row["ms_email"] is not None
    return {
        "id": int(row["id"]),
        "name": row["name"],
        "username": row["username"],
        "role": row["role"],
        "state": row["state"],
        "has_avatar": bool(row["has_avatar"]),
        "in_bot": in_bot,
        "allowlisted": bool(row["allowlisted"]),
        "email": row["ms_email"],
        "waiting": row["state"] == "pending" and signs_in,
        "created_at": row["created_at"],
    }


def people(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    """Every users row, strangers included (the one list that names them, to an admin),
    by name: `in_bot` (has a Telegram account), `allowlisted` (the username or the phone
    is on the list), `email` (their Microsoft account's, TT-102), `waiting` (pending and in
    the bot or signed in with Microsoft: waits for an admin)."""
    rows = conn.execute(f"{_PEOPLE_SQL} ORDER BY casefold(u.name), u.id").fetchall()
    return [_person_json(row) for row in rows]


def person_json(conn: sqlite3.Connection, user_id: int) -> dict[str, Any] | None:
    """One row of `people`, as it is now."""
    row = conn.execute(f"{_PEOPLE_SQL} WHERE u.id = ?", (user_id,)).fetchone()
    return _person_json(row) if row else None


def allowlist_entries(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    """The allowlist, oldest first: `entry` as `entry_text` names it, the note, who added
    it (null for the environment and scripts/admin.py) and when."""
    rows = conn.execute(
        "SELECT a.kind, a.value, a.note, a.created_at, a.added_by, u.name AS added_by_name "
        "FROM allowlist a LEFT JOIN users u ON u.id = a.added_by "
        "ORDER BY a.created_at, a.kind, a.value"
    ).fetchall()
    return [
        {
            "kind": row["kind"],
            "entry": entry_text(row["kind"], row["value"]),
            "note": row["note"],
            "added_by": (
                {"id": int(row["added_by"]), "name": row["added_by_name"]}
                if row["added_by"] is not None
                else None
            ),
            "created_at": row["created_at"],
        }
        for row in rows
    ]


# --- the trail ----------------------------------------------------------------------------


def _record(
    conn: sqlite3.Connection, actor: User, type: str, user_id: int | None, payload: dict[str, Any]
) -> None:
    """One `admin_events` row, inside the caller's transaction."""
    conn.execute(
        "INSERT INTO admin_events (actor_id, type, user_id, payload, created_at) "
        "VALUES (?, ?, ?, ?, ?)",
        (actor.id, type, user_id, json.dumps(payload, ensure_ascii=False), now_iso()),
    )


def record_admin_event(
    conn: sqlite3.Connection, actor: User, type: str, user_id: int | None, payload: dict[str, Any]
) -> None:
    """`_record` for another module's act (TT-107: the team page's save)."""
    _record(conn, actor, type, user_id, payload)


def mask_entry(stored: str) -> str:
    """A removed entry as `remove` gives it and the trail stores it (`@name` or the
    phone), as an answer shows it: the phone masked."""
    return stored if stored.startswith("@") else mask_phone(stored)


def _log_item(row: sqlite3.Row) -> dict[str, Any]:
    try:
        payload = json.loads(row["payload"] or "{}")
    except json.JSONDecodeError:
        payload = {}
    if not isinstance(payload, dict):
        payload = {}
    item: dict[str, Any] = {
        "id": int(row["id"]),
        "type": row["type"],
        "at": row["created_at"],
        "by": {"id": int(row["actor_id"]), "name": row["actor_name"]},
        "person": (
            {"id": int(row["user_id"]), "name": row["person_name"], "username": row["username"]}
            if row["user_id"] is not None
            else None
        ),
    }
    kind, value = payload.get("kind"), payload.get("value")
    if isinstance(kind, str) and isinstance(value, str):
        item["entry"] = entry_text(kind, value)
    for key in (
        "from",
        "to",
        "added",
        "admitted",
        "created",
        "restored",
        "email",
        "merged",
        "via",  # TT-107: the team page's save, by `session` or `key`
        "bytes",
        "cleared",
    ):
        if key in payload:
            item[key] = payload[key]
    entries = payload.get("entries")
    if isinstance(entries, list):
        item["entries"] = [mask_entry(str(entry)) for entry in entries]
    return item


def admin_log(conn: sqlite3.Connection, limit: int = LOG_LIMIT) -> list[dict[str, Any]]:
    """The trail, newest first: who did what to whom, and when; phones masked."""
    rows = conn.execute(
        "SELECT e.*, a.name AS actor_name, p.name AS person_name, p.username AS username "
        "FROM admin_events e JOIN users a ON a.id = e.actor_id "
        "LEFT JOIN users p ON p.id = e.user_id ORDER BY e.id DESC LIMIT ?",
        (limit,),
    ).fetchall()
    return [_log_item(row) for row in rows]


# --- the outbox, read (TT-82) -------------------------------------------------------------

# A row's moment: delivered, else given up, else written (a pending row).
_MOMENT = "coalesce(d.delivered_at, d.failed_at, d.created_at)"
# A list's rows (TT-79) are one message whatever its parts: `_attempt_list` (app/events.py)
# stamps every row of one person's list from one actor on one outlet with its pass's one
# moment. A group of one task (one row, or a task's line with the notes under it) went as
# the ordinary message: a message, not a list; a list spans two or more tasks.
_LIST_KEY = (
    "CASE WHEN d.digest = 1 AND d.delivered_at IS NOT NULL THEN d.user_id || ' ' || "
    "d.outlet || ' ' || coalesce(e.actor_id, 0) || ' ' || d.delivered_at END"
)
_ROWS_FROM = (
    "FROM notification_deliveries d JOIN events e ON e.id = d.event_id "
    "JOIN users u ON u.id = d.user_id"
)
# The active people's rows from `:since` on (`:user`: that person's alone); TT-93: none about
# a task on a board outside `:seen` (a JSON list of board ids, `visible_board_ids`).
_ROWS_WHERE = (
    f"WHERE u.state = 'active' AND {_MOMENT} >= :since AND (:user IS NULL OR d.user_id = :user) "
    "AND NOT EXISTS (SELECT 1 FROM tasks st WHERE st.id = e.task_id "
    "AND st.board_id NOT IN (SELECT value FROM json_each(:seen)))"
)
# Those rows, each with its list key and its group's first and last task (`r`: a group
# spans two or more tasks when they differ).
_ROWS_CTE = (
    f"WITH w AS (SELECT d.user_id, d.digest, d.delivered_at, d.failed_at, e.task_id, "
    f"{_MOMENT} AS at, {_LIST_KEY} AS list_key {_ROWS_FROM} {_ROWS_WHERE}), "
    "r AS (SELECT *, MIN(task_id) OVER (PARTITION BY list_key) AS first_task, "
    "MAX(task_id) OVER (PARTITION BY list_key) AS last_task FROM w) "
)
_COUNTS = (
    "SUM(delivered_at IS NOT NULL) AS events, "
    "SUM(delivered_at IS NOT NULL AND digest = 0) + COUNT(DISTINCT list_key) AS messages, "
    "COUNT(DISTINCT CASE WHEN first_task < last_task THEN list_key END) AS lists, "
    "SUM(failed_at IS NOT NULL) AS failed, "
    "SUM(delivered_at IS NULL AND failed_at IS NULL) AS pending"
)
NOTIFY_PEOPLE_SQL = (
    f"{_ROWS_CTE}SELECT user_id, {_COUNTS}, MAX(delivered_at) AS last_message_at "
    "FROM r GROUP BY user_id"
)
# Per UTC hour: Kyiv is whole hours off UTC, so an hour lies inside one Kyiv day.
NOTIFY_HOURS_SQL = (
    f"{_ROWS_CTE}SELECT substr(at, 1, 13) AS hour, {_COUNTS} FROM r GROUP BY hour ORDER BY hour"
)
NOTIFY_RECENT_SQL = (
    f"SELECT d.event_id, d.outlet, d.digest, d.attempts, d.last_error, d.delivered_at, "
    f"d.failed_at, {_MOMENT} AS at, e.task_id, e.type, e.actor_id, a.username AS a_username, "
    f"a.name AS a_name, u.username, u.name {_ROWS_FROM} "
    f"LEFT JOIN users a ON a.id = e.actor_id {_ROWS_WHERE} "
    "ORDER BY at DESC, d.rowid DESC LIMIT :limit"
)
_ACTIVE_SQL = (
    "SELECT id, name, username, notify_mode, notify_outlets, bot_blocked_at FROM users "
    "WHERE state = 'active' AND (:user IS NULL OR id = :user) ORDER BY casefold(name), id"
)
_ZERO = {"messages": 0, "events": 0, "lists": 0, "failed": 0, "pending": 0}


def _handle(username: str | None, name: str | None) -> str | None:
    """A person as the answer names them: `@username`, else their name."""
    return f"@{username}" if username else name


def _kyiv_day(hour: str) -> str:
    """The team's day of a UTC hour `YYYY-MM-DDTHH`."""
    moment = datetime.fromisoformat(f"{hour}:00:00+00:00")
    return moment.astimezone(clock.team_zone()).date().isoformat()


def _recent_item(row: sqlite3.Row) -> dict[str, Any]:
    state = "delivered" if row["delivered_at"] else "failed" if row["failed_at"] else "pending"
    item: dict[str, Any] = {
        "event_id": int(row["event_id"]),
        "task_id": int(row["task_id"]),
        "type": row["type"],
        "actor": _handle(row["a_username"], row["a_name"]) if row["actor_id"] else None,
        "user": _handle(row["username"], row["name"]),
        "outlet": row["outlet"],
        "digest": bool(row["digest"]),
        "state": state,
        "at": row["at"],
        "attempts": int(row["attempts"]),
    }
    if row["last_error"]:
        item["error"] = redact_bot_token(str(row["last_error"]))[:ERROR_SHOWN]
    return item


def notifications(
    conn: sqlite3.Connection,
    *,
    days: int = NOTIFY_DAYS,
    user_id: int | None = None,
    limit: int = LOG_LIMIT,
    today: date | None = None,
    seen: frozenset[int],
) -> dict[str, Any]:
    """The bot's last `days` Kyiv days up to today (`GET /api/admin/notifications`), from
    the outbox: per active person (zeros too) `events` (rows delivered), `messages` (what
    they made: a row is one, a list one whatever its parts), `lists` (the messages
    spanning two or more tasks), `failed` (given up), `pending` (waiting); the same per
    day that has a row; the newest `limit` rows. Every SELECT reads one snapshot, so a
    row the delivery loop stamps meanwhile cannot put the days one row off the people.
    `user_id`: that person's alone, 404 when they are not an active person. TT-93: no row
    or count about a task on a board outside `seen` (an api token: the public boards)."""
    if user_id is not None:
        found = get_user(conn, user_id)
        if found is None or not found.is_active:
            raise ApiError(404, "not_found", f"user {user_id} not found")
    first = (today or clock.team_today()) - timedelta(days=days - 1)
    args = {
        "since": day_start(first),
        "user": user_id,
        "limit": limit,
        "seen": json.dumps(sorted(seen)),
    }

    def build(c: sqlite3.Connection) -> dict[str, Any]:
        counts = {int(row["user_id"]): row for row in c.execute(NOTIFY_PEOPLE_SQL, args)}
        people_out: list[dict[str, Any]] = []
        for row in c.execute(_ACTIVE_SQL, args):
            counted = counts.get(int(row["id"]))
            people_out.append(
                {
                    "id": int(row["id"]),
                    "username": _handle(row["username"], row["name"]),
                    "mode": row["notify_mode"],
                    "outlets": row["notify_outlets"],
                    "blocked_since": row["bot_blocked_at"],
                    **({key: int(counted[key]) for key in _ZERO} if counted else _ZERO),
                    "last_message_at": counted["last_message_at"] if counted else None,
                }
            )
        per_day: dict[str, dict[str, int]] = {}
        for row in c.execute(NOTIFY_HOURS_SQL, args):
            day = per_day.setdefault(
                _kyiv_day(row["hour"]), {"messages": 0, "events": 0, "failed": 0}
            )
            for key in day:
                day[key] += int(row[key])
        return {
            "since": args["since"],
            "until": now_iso(),
            "people": people_out,
            "days": [{"day": day, **numbers} for day, numbers in per_day.items()],
            "recent": [_recent_item(row) for row in c.execute(NOTIFY_RECENT_SQL, args)],
        }

    return _in_read_snapshot(conn, build)


# --- the acts -----------------------------------------------------------------------------


def _holder(conn: sqlite3.Connection, kind: str, value: str) -> User | None:
    """The row that holds an entry: the phone's, or the username's (a row bound to a
    Telegram account first, app/bot/access.py)."""
    if kind == "phone":
        return get_user_by_phone(conn, value)
    return find_user_by_username(conn, value)


def _set_state(conn: sqlite3.Connection, user_id: int, state: str) -> None:
    conn.execute("UPDATE users SET state = ? WHERE id = ?", (state, user_id))


def _insert_entry(conn: sqlite3.Connection, kind: str, value: str, note: str, actor: User) -> bool:
    """The entry (idempotent by its key), inside the caller's transaction; True if new."""
    cur = conn.execute(
        "INSERT OR IGNORE INTO allowlist (kind, value, note, added_by, created_at) "
        "VALUES (?, ?, ?, ?, ?)",
        (kind, value, note, actor.id, now_iso()),
    )
    return cur.rowcount == 1


def _require(conn: sqlite3.Connection, user_id: int) -> User:
    user = get_user(conn, user_id)
    if user is None:
        raise ApiError(404, "not_found", f"user {user_id} not found")
    return user


@dataclass(frozen=True)
class Allowed:
    """What an allow did: the entry (`kind`, `value` as stored), whether it was new, the
    row that holds it now, and what happened to that row."""

    kind: str
    value: str
    added: bool
    person: User | None
    admitted: bool = False  # a person who was waiting (pending, in the bot) is in now
    created: bool = False  # a pending teammate row made with the name given
    restored: bool = False  # a removed teammate who never opened the bot is pending again

    @property
    def changed(self) -> bool:
        return self.added or self.admitted or self.created or self.restored

    @property
    def entry(self) -> str:
        return entry_text(self.kind, self.value)

    @property
    def tell(self) -> User | None:
        """Who hears `access.approved` (the person let in now), or nobody."""
        return self.person if self.admitted else None


def allow(
    conn: sqlite3.Connection,
    actor: User,
    raw_entry: object,
    name: object = None,
    *,
    note: str | None = None,
    admit_waiting: bool = True,
) -> Allowed:
    """Put an entry on the allowlist (`@username`, or a phone with `+` / `00`: the bot's
    strict parser), noted `added by <admin>` unless `note` says otherwise.

    The row that holds it: a WAITING one (pending, in the bot) is let in now and is to be
    told (the bot's /allow passes `admit_waiting=False`: its reply points the admin at
    /approve instead); a disabled one with no Telegram account (a removed teammate who
    never opened the bot) is pending again, the undo of `remove` (the bot binds that row
    at first contact, history intact). No row holds a username and `name` is given: a
    pending member row is made with that name and the username as typed (TT-60: a task
    can go to them at once). Anything else is left as it is.
    """
    entry = parse_entry(raw_entry) if isinstance(raw_entry, str) else None
    if entry is None or not isinstance(raw_entry, str):
        raise bad_request("bad_entry", ENTRY_RULE)
    kind, value = entry
    clean: str | None = None
    if name is not None:
        if kind != "username":
            raise bad_request(
                "bad_request", "name goes with a username entry only (a phone names nobody)"
            )
        clean = clean_name(name)
        if clean is None:
            raise bad_request("bad_name", f"name: {NAME_RULE}")
    typed = raw_entry.strip().removeprefix("@")  # the username as typed, case kept
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        added = _insert_entry(conn, kind, value, note or f"added by {actor.name}", actor)
        holder = _holder(conn, kind, value)
        admitted = restored = created = False
        if holder is not None:
            if admit_waiting and holder.state == "pending" and holder.telegram_id is not None:
                _set_state(conn, holder.id, "active")
                admitted = True
            elif holder.state == "disabled" and holder.telegram_id is None:
                _set_state(conn, holder.id, "pending")
                restored = True
        elif clean is not None:
            cur = conn.execute(
                "INSERT INTO users (name, username, role, state, created_at) "
                "VALUES (?, ?, 'member', 'pending', ?)",
                (clean, typed, now_iso()),
            )
            assert cur.lastrowid is not None
            holder = get_user(conn, cur.lastrowid)
            created = True
        person = get_user(conn, holder.id) if holder is not None else None
        result = Allowed(kind, value, added, person, admitted, created, restored)
        if result.changed:
            payload = {
                "kind": kind,
                "value": value,
                "added": added,
                "admitted": admitted,
                "created": created,
                "restored": restored,
            }
            _record(conn, actor, "allowed", person.id if person else None, payload)
    if result.changed:
        what: list[str] = []
        if person is not None:
            what += [f"user #{person.id} let in"] if admitted else []
            what += [f"created user #{person.id}"] if created else []
            what += [f"user #{person.id} pending again"] if restored else []
        suffix = f" ({', '.join(what)})" if what else ""
        log.info("admin: user #%d allowed %s%s", actor.id, result.entry, suffix)
    return result


@dataclass(frozen=True)
class Approved:
    """What an approve did: the person as they are now, whether they got in now, and the
    state they were in before."""

    person: User
    changed: bool
    before: str

    @property
    def tell(self) -> User | None:
        return self.person if self.changed and self.person.telegram_id is not None else None


def _has_microsoft(conn: sqlite3.Connection, user_id: int) -> bool:
    return (
        conn.execute("SELECT 1 FROM microsoft_links WHERE user_id = ?", (user_id,)).fetchone()
        is not None
    )


def approve(conn: sqlite3.Connection, actor: User, user_id: int) -> Approved:
    """Let in a person who wrote to the bot or signed in with Microsoft (TT-102): pending
    (waiting) or disabled (removed: the undo of `remove`) becomes active and, when in the
    bot, is to be told; an active one is left as it is. 404 for nobody; 409 for a person
    with neither (their way in is an allowlist entry)."""
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        target = _require(conn, user_id)
        if target.is_active:
            return Approved(target, False, target.state)
        if target.telegram_id is None and not _has_microsoft(conn, target.id):
            raise ApiError(
                409,
                "conflict",
                f"user {user_id} has not written to the bot yet: put their @username or "
                "phone on the allowlist",
            )
        _set_state(conn, target.id, "active")
        _record(conn, actor, "approved", target.id, {"from": target.state})
        person = _require(conn, target.id)
    log.info("admin: user #%d approved user #%d", actor.id, target.id)
    return Approved(person, True, target.state)


@dataclass(frozen=True)
class BotApproved:
    """The bot's /approve: whether the entry it was given was new, the person it names
    (None: nobody holds that entry yet), whether they got in now."""

    added: bool
    person: User | None
    changed: bool


def bot_approve(
    conn: sqlite3.Connection,
    actor: User,
    *,
    user_id: int | None = None,
    entry: tuple[str, str] | None = None,
    note: str | None = None,
) -> BotApproved:
    """/approve <telegram id | entry> (app/bot/handlers/admin.py), as it always worked: an
    entry goes on the allowlist first; the person it names (or the one of `user_id`) who
    is not active becomes active, whatever their state and whether or not they are in
    the bot. One trail row: `approved` when someone got in (with the entry, if one
    came), else `allowed` when only the entry was new."""
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        added = False
        target: User | None
        if entry is not None:
            kind, value = entry
            added = _insert_entry(conn, kind, value, note or f"added by {actor.name}", actor)
            target = _holder(conn, kind, value)
        else:
            target = get_user(conn, user_id) if user_id is not None else None
        changed = target is not None and not target.is_active
        if target is not None and changed:
            _set_state(conn, target.id, "active")
            payload: dict[str, Any] = {"from": target.state}
            if entry is not None:
                payload |= {"kind": entry[0], "value": entry[1], "added": added}
            _record(conn, actor, "approved", target.id, payload)
        elif added and entry is not None:
            payload = {
                "kind": entry[0],
                "value": entry[1],
                "added": True,
                "admitted": False,
                "created": False,
                "restored": False,
            }
            _record(conn, actor, "allowed", target.id if target else None, payload)
        person = get_user(conn, target.id) if target is not None else None
    if target is not None and changed:
        log.info("admin: user #%d approved user #%d", actor.id, target.id)
    elif added and entry is not None:
        log.info("admin: user #%d allowed %s", actor.id, entry_text(*entry))
    return BotApproved(added, person, changed)


@dataclass(frozen=True)
class Attached:
    """TT-102: a waiting Microsoft account moved onto a teammate: the teammate as they are
    now (`person`), the empty waiting row taken out (`merged`), the account's email."""

    person: User
    merged: User
    email: str


def attach_microsoft(
    conn: sqlite3.Connection, settings: Settings, actor: User, user_id: int, into_id: int
) -> Attached:
    """The person `user_id` signed in with Microsoft and waits, but is already a teammate
    (`into_id`, met through Telegram): the account moves to the teammate, so their next
    Microsoft sign-in is them; the waiting row is taken out as `remove` does (disabled,
    one `removed` row; nothing else held it). One `attached` row on the teammate.

    Refused: nobody (404), the same person twice (400), a waiting row that is not a
    Microsoft sign-up (no account, in the bot, not pending: 409), a teammate who is not
    active or already has a Microsoft account (409)."""
    if user_id == into_id:
        raise bad_request("bad_request", "as_user_id must be another person than user_id")
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        source = _require(conn, user_id)
        target = _require(conn, into_id)
        row = conn.execute(
            "SELECT email FROM microsoft_links WHERE user_id = ?", (source.id,)
        ).fetchone()
        if row is None or source.state != "pending" or source.telegram_id is not None:
            raise ApiError(
                409,
                "conflict",
                f"user {user_id} is not a waiting Microsoft sign-up: approve them instead",
            )
        if not target.is_active:
            raise ApiError(409, "conflict", f"user {into_id} is {target.state}: approve them first")
        if _has_microsoft(conn, target.id):
            raise ApiError(
                409, "conflict", f"user {into_id} already signs in with another Microsoft account"
            )
        email = str(row["email"])
        conn.execute(
            "UPDATE microsoft_links SET user_id = ? WHERE user_id = ?", (target.id, source.id)
        )
        _set_state(conn, source.id, "disabled")
        _record(conn, actor, "removed", source.id, {"from": source.state, "entries": []})
        _record(conn, actor, "attached", target.id, {"email": email, "merged": source.id})
        person, merged = _require(conn, target.id), _require(conn, source.id)
    forget_avatar(conn, settings, source.id)  # as `remove` does
    log.info(
        "admin: user #%d attached user #%d's Microsoft account to user #%d",
        actor.id,
        source.id,
        target.id,
    )
    return Attached(person, merged, email)


@dataclass(frozen=True)
class RoleSet:
    person: User
    changed: bool
    before: str


def set_role(
    conn: sqlite3.Connection, settings: Settings, actor: User, user_id: int, role: object
) -> RoleSet:
    """Make an active person an admin or a member. Refused: another role than the two
    (400), nobody (404), your own role (403: with one admin a self-demotion would lock
    everybody out), a person who is not active (409), a demotion of a person the
    environment names an admin (409 naming the variable): a Telegram id in
    `ADMIN_TELEGRAM_IDS` (the next message or deploy promotes them again) or a username in
    `ADMIN_USERNAMES` (the owner's ruling, 2026-09-25: the admin stays known by username,
    so an admin's agent cannot demote the owner). The current role is a no-op."""
    if not isinstance(role, str) or role not in ROLES:
        raise bad_request("bad_request", f"role: one of {', '.join(ROLES)}")
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        target = _require(conn, user_id)
        if target.id == actor.id:
            raise ApiError(403, "forbidden", "you cannot change your own role")
        if not target.is_active:
            raise ApiError(
                409,
                "conflict",
                f"user {user_id} is {target.state}: only an active person's role changes",
            )
        if target.role == role:
            return RoleSet(target, False, target.role)
        variable = _env_admin(settings, target) if role != "admin" else None
        if variable == "ADMIN_TELEGRAM_IDS":
            raise ApiError(
                409,
                "conflict",
                f"user {user_id} is in ADMIN_TELEGRAM_IDS: the bot makes them an admin again "
                "at their next message and at every deploy; the variable has to drop the id "
                "first",
            )
        if variable == "ADMIN_USERNAMES":
            raise ApiError(
                409,
                "conflict",
                f"user {user_id} is in ADMIN_USERNAMES: the environment names them an admin; "
                "the variable has to drop the username first",
            )
        conn.execute("UPDATE users SET role = ? WHERE id = ?", (role, target.id))
        _record(conn, actor, "role_changed", target.id, {"from": target.role, "to": role})
        person = _require(conn, target.id)
    log.info("admin: user #%d: user #%d role %s -> %s", actor.id, target.id, target.role, role)
    return RoleSet(person, True, target.role)


@dataclass(frozen=True)
class Removed:
    """What a remove did (or, dry, would do): the person, whether anything changes, the
    allowlist entries that go (as stored: `@name` or the phone), their open tasks (they
    stay on them as history), the env lists that still hold them."""

    person: User
    changed: bool
    entries: tuple[str, ...]
    open_tasks: int
    in_env: tuple[str, ...]
    before: str


def _entries_of(conn: sqlite3.Connection, user: User) -> list[tuple[str, str]]:
    """The person's allowlist rows: the username's entry and their phone's."""
    rows = conn.execute(
        "SELECT kind, value FROM allowlist WHERE (kind = 'username' AND value = lower(?)) "
        "OR (kind = 'phone' AND value = ?) ORDER BY kind DESC, value",
        (user.username, user.phone),
    ).fetchall()
    return [(str(row["kind"]), str(row["value"])) for row in rows]


def open_tasks_of(conn: sqlite3.Connection, user_id: int, seen: frozenset[int]) -> int:
    """The open (not closed, TT-38a) tasks, subtasks included, that have the person as an
    assignee, on the boards in `seen` (TT-93: the caller's; an api token the public ones)."""
    on = ", ".join(str(int(i)) for i in sorted(seen)) or "NULL"
    row = conn.execute(
        "SELECT COUNT(DISTINCT t.id) FROM tasks t JOIN task_assignees ta ON ta.task_id = t.id "
        f"WHERE ta.user_id = ? AND {open_sql('t')} AND t.board_id IN ({on})",
        (user_id,),
    ).fetchone()
    return int(row[0])


def in_env(settings: Settings, user: User) -> tuple[str, ...]:
    """The env lists that hold the person's username or phone: `seed()` puts such an
    entry back at every startup (app/db.py)."""
    names: list[str] = []
    key = normalize_username(user.username) if user.username else None
    if key is not None and key in settings.allowed_usernames:
        names.append("ALLOWED_USERNAMES")
    if user.phone is not None and user.phone in settings.allowed_phones:
        names.append("ALLOWED_PHONES")
    return tuple(names)


def _env_admin(settings: Settings, user: User) -> str | None:
    """The variable that lets the person back in as an admin whatever the DB says."""
    if user.telegram_id is not None and user.telegram_id in settings.admin_telegram_ids:
        return "ADMIN_TELEGRAM_IDS"
    key = normalize_username(user.username) if user.username else None
    if key is not None and key in settings.admin_usernames:
        return "ADMIN_USERNAMES"
    return None


def remove(
    conn: sqlite3.Connection,
    settings: Settings,
    actor: User,
    user_id: int,
    dry_run: bool = False,
    *,
    seen: frozenset[int],
) -> Removed:
    """Take a person out of the team: `disabled`, their allowlist entries gone (the
    username's and their phone's, whatever door added them), one `removed` row; after
    the commit their stored photo goes. Their tokens and sessions stay as rows and open
    nothing from now on (every door refuses a person who is not active). Their tasks keep
    them (assignee, creator, comments, events): history. Nobody is told.

    Refused: nobody (404), yourself (403), a person the environment lets back in (409:
    `ADMIN_TELEGRAM_IDS`, `ADMIN_USERNAMES`). A person already disabled with no entry left
    is a no-op. `dry_run` answers the same and writes nothing.
    """
    with conn:
        conn.execute("BEGIN" if dry_run else "BEGIN IMMEDIATE")
        target = _require(conn, user_id)
        if target.id == actor.id:
            raise ApiError(403, "forbidden", "you cannot remove yourself")
        variable = _env_admin(settings, target)
        if variable is not None:
            raise ApiError(
                409,
                "conflict",
                f"user {user_id} is in {variable}: the bot lets them back in as an admin "
                "whatever this says; the variable has to drop them first",
            )
        entries = _entries_of(conn, target)
        shown = tuple(f"@{value}" if kind == "username" else value for kind, value in entries)
        result = Removed(
            target,
            target.state != "disabled" or bool(entries),
            shown,
            open_tasks_of(conn, target.id, seen),
            in_env(settings, target),
            target.state,
        )
        if dry_run or not result.changed:
            return result
        _set_state(conn, target.id, "disabled")
        for kind, value in entries:
            conn.execute("DELETE FROM allowlist WHERE kind = ? AND value = ?", (kind, value))
        _record(conn, actor, "removed", target.id, {"from": target.state, "entries": list(shown)})
    forget_avatar(conn, settings, target.id)  # as `set_state` does for a state not active
    log.info("admin: user #%d removed user #%d", actor.id, target.id)
    return Removed(
        _require(conn, target.id),
        True,
        shown,
        result.open_tasks,
        result.in_env,
        target.state,
    )
