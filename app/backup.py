"""The redacted export, the full backup image, restore, and the nightly job.

Two shapes, on purpose (orchestrator decision D1):

- `export_redacted()` answers `GET /api/export`. It is an API response, so it
  never carries phones, Telegram ids or token hashes (docs/API.md).
- `backup_image()` is written to `DATA_DIR/backups/tasks-YYYY-MM-DD.json` and
  is a full restore image: users with every column, the allowlist, api tokens
  (hashes and metadata, never clear tokens), boards, tasks, task assignees,
  comments, events, mentions (TT-35), the link index (TT-21), the trail of the
  admin acts (TT-68), the attachment rows (TT-20a: every row, the trash's too; never
  the bytes, which live once in `DATA_DIR/files/`), the statuses (TT-38a), the people's
  Teams chats (TT-67, `teams_links`: a restore keeps who connected Teams), the tasks'
  blocked_by (TT-77, `task_links`; in the export too), a private board's viewers
  (TT-93, `board_viewers`), the people's Microsoft accounts (TT-102, `microsoft_links`),
  the team page (TT-107, `team_page`).
  The profile
  photos (TT-14, `DATA_DIR/avatars/`) are not in it: they can be fetched from
  Telegram again, so the image only lists their file names (`avatars`).
  `restore_image()` loads it into a freshly migrated DB; an image written by
  an older schema is first brought up to date (`IMAGE_UPGRADES`).

Both snapshots are read inside one transaction, so a write landing between the
SELECTs cannot produce a file whose rows reference each other inconsistently.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import sqlite3
from collections.abc import Callable
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from typing import Any

from app.attachments import after_backup
from app.avatars import avatar_names
from app.boards import Seen, seen_sql
from app.config import BACKUP_KEEP, DONE_STATUS, REPEATING_STATUS, STATUSES, Settings
from app.db import (
    BOARDS_ADMIN_MIGRATION,
    DIGEST_MIGRATION,
    DONE_BLUE_MIGRATION,
    MICROSOFT_MIGRATION,
    PRIVATE_MIGRATION,
    TEAM_PAGE_MIGRATION,
    connect,
    now_iso,
    schema_version,
)
from app.links import backfill_links
from app.mentions import backfill_mentions
from app.statuses import BUILTIN_COLORS

log = logging.getLogger(__name__)

# ASCII digits only and a full match: `\d` would accept any Unicode digit and
# `$` a trailing newline, and rotation must touch only the files this job writes.
BACKUP_NAME_RE = re.compile(r"tasks-[0-9]{4}-[0-9]{2}-[0-9]{2}\.json")
BACKUP_AT = time(0, 5)  # UTC, a few minutes after midnight

_PUBLIC_USER_COLUMNS = "id, name, username, role, state, created_at"
# Insertion order within a task is the assignee order, so the restore keeps it.
_ASSIGNEES_SQL = "SELECT task_id, user_id, added_at FROM task_assignees ORDER BY task_id, rowid"
_LINKS_SQL = "SELECT * FROM task_links ORDER BY task_id, blocked_by_id"
_VIEWERS_SQL = "SELECT * FROM board_viewers ORDER BY board_id, user_id"

# Restore order follows the foreign keys.
IMAGE_TABLES: tuple[str, ...] = (
    "users",
    "allowlist",
    "boards",
    "board_viewers",  # TT-93: a private board's people, after the users and the boards
    # TT-38a: before the tasks (a task's status must be a status's name: the trigger)
    "statuses",
    "tasks",
    "task_links",  # TT-77: a task's blocked_by, after the tasks both ends name
    "task_assignees",
    "comments",
    "attachments",  # TT-20a: the rows (no bytes), after the tasks and comments they name
    "events",
    "api_tokens",
    "teams_links",  # TT-67: a person's Teams chat, after the users it belongs to
    "microsoft_links",  # TT-102: a person's Microsoft account, after the users
    "team_page",  # TT-107: the stored team page (none: the file), after the users
    "monday_map",
    "mentions",
    "links",  # TT-21: after the tasks, the comments and the users it points at
    "admin_events",  # TT-68: the trail of the admin acts, after the users it names
)


def _rows(conn: sqlite3.Connection, sql: str) -> list[dict[str, Any]]:
    return [dict(row) for row in conn.execute(sql).fetchall()]


def _events(conn: sqlite3.Connection, where: str = "") -> list[dict[str, Any]]:
    events = _rows(conn, f"SELECT * FROM events {where} ORDER BY id")
    for event in events:
        try:
            event["payload"] = json.loads(event["payload"] or "{}")
        except json.JSONDecodeError:
            event["payload"] = {}
    return events


def _task_links(conn: sqlite3.Connection) -> dict[str, list[dict[str, Any]]]:
    """TT-77: `{"task_links": rows}`, the tasks' blocked_by as stored; nothing from a DB
    before migration 23 (the image of an older DB, which a test of an earlier upgrade
    takes, carries no key it never had)."""
    found = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'task_links'"
    ).fetchone()
    return {"task_links": _rows(conn, _LINKS_SQL)} if found else {}


def _board_viewers(conn: sqlite3.Connection) -> dict[str, list[dict[str, Any]]]:
    """TT-93: `{"board_viewers": rows}`; nothing from a DB before PRIVATE_MIGRATION (as
    `_task_links`)."""
    found = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'board_viewers'"
    ).fetchone()
    return {"board_viewers": _rows(conn, _VIEWERS_SQL)} if found else {}


def _microsoft_links(conn: sqlite3.Connection) -> dict[str, list[dict[str, Any]]]:
    """TT-102: `{"microsoft_links": rows}`; nothing from a DB before MICROSOFT_MIGRATION."""
    found = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'microsoft_links'"
    ).fetchone()
    return (
        {"microsoft_links": _rows(conn, "SELECT * FROM microsoft_links ORDER BY user_id")}
        if found
        else {}
    )


def _team_page(conn: sqlite3.Connection) -> dict[str, list[dict[str, Any]]]:
    """TT-107: `{"team_page": rows}`; nothing from a DB before TEAM_PAGE_MIGRATION."""
    found = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'team_page'"
    ).fetchone()
    return {"team_page": _rows(conn, "SELECT * FROM team_page ORDER BY id")} if found else {}


def _in_read_snapshot(
    conn: sqlite3.Connection, build: Callable[[sqlite3.Connection], dict[str, Any]]
) -> dict[str, Any]:
    """Run `build` inside one read transaction (one WAL snapshot for every SELECT)."""
    started = not conn.in_transaction
    if started:
        conn.execute("BEGIN")
    try:
        return build(conn)
    finally:
        if started:
            conn.rollback()  # read-only: nothing to keep


def export_redacted(conn: sqlite3.Connection, seen: Seen) -> dict[str, Any]:
    """`GET /api/export`: no phones, no Telegram ids, no tokens of any kind; TT-93: only
    the boards in `seen` and what lives on them (an admin's api token: the public ones)."""
    boards = seen_sql("board_id", seen)
    tasks = f"task_id IN (SELECT id FROM tasks WHERE {boards})"

    def build(c: sqlite3.Connection) -> dict[str, Any]:
        return {
            "exported_at": now_iso(),
            "schema_version": schema_version(c),
            "users": _rows(c, f"SELECT {_PUBLIC_USER_COLUMNS} FROM users ORDER BY id"),
            "boards": _rows(c, f"SELECT * FROM boards WHERE {seen_sql('id', seen)} ORDER BY id"),
            "board_viewers": _rows(
                c, f"SELECT * FROM board_viewers WHERE {boards} ORDER BY board_id, user_id"
            ),
            # TT-38a: rows as stored (a reader gets the kinds, the colours and the order)
            "statuses": _rows(c, "SELECT * FROM statuses ORDER BY position, id"),
            "tasks": _rows(c, f"SELECT * FROM tasks WHERE {boards} ORDER BY id"),
            # TT-77: blocked_by, rows as stored, both ends on a board in `seen`
            "task_links": _rows(
                c,
                f"SELECT * FROM task_links WHERE {tasks} AND blocked_by_id IN "
                f"(SELECT id FROM tasks WHERE {boards}) ORDER BY task_id, blocked_by_id",
            ),
            "task_assignees": _rows(
                c,
                f"SELECT task_id, user_id, added_at FROM task_assignees WHERE {tasks} "
                "ORDER BY task_id, rowid",
            ),
            "comments": _rows(c, f"SELECT * FROM comments WHERE {tasks} ORDER BY id"),
            # TT-20a: rows as stored, the trash's included (`deleted_at`); no bytes
            "attachments": _rows(c, f"SELECT * FROM attachments WHERE {tasks} ORDER BY id"),
            "events": _events(c, f"WHERE {tasks}"),
        }

    return _in_read_snapshot(conn, build)


def backup_image(conn: sqlite3.Connection) -> dict[str, Any]:
    """The nightly file: everything needed to rebuild the DB, tokens only as hashes.

    Sessions and login links are left out on purpose: they are short-lived, and
    after a restore people simply log in again.
    """

    def build(c: sqlite3.Connection) -> dict[str, Any]:
        return {
            "exported_at": now_iso(),
            "schema_version": schema_version(c),
            "users": _rows(c, "SELECT * FROM users ORDER BY id"),
            "allowlist": _rows(c, "SELECT * FROM allowlist ORDER BY kind, value"),
            "boards": _rows(c, "SELECT * FROM boards ORDER BY id"),
            **_board_viewers(c),  # TT-93
            "statuses": _rows(c, "SELECT * FROM statuses ORDER BY id"),  # TT-38a
            "tasks": _rows(c, "SELECT * FROM tasks ORDER BY id"),
            **_task_links(c),  # TT-77
            "task_assignees": _rows(c, _ASSIGNEES_SQL),
            "comments": _rows(c, "SELECT * FROM comments ORDER BY id"),
            # TT-20a: every row, the trash's too (a restore on this volume within the 30
            # days finds a deleted file's bytes); the bytes stay in DATA_DIR/files/
            "attachments": _rows(c, "SELECT * FROM attachments ORDER BY id"),
            "events": _events(c),
            "api_tokens": _rows(c, "SELECT * FROM api_tokens ORDER BY id"),
            # TT-67: who connected Teams (the conversation reference, the block)
            "teams_links": _rows(c, "SELECT * FROM teams_links ORDER BY user_id"),
            **_microsoft_links(c),  # TT-102: who signs in with Microsoft
            "monday_map": _rows(c, "SELECT * FROM monday_map ORDER BY kind, monday_id"),
            # rowid order: the order people were first named in a text (TT-35)
            "mentions": _rows(c, "SELECT kind, ref_id, user_id FROM mentions ORDER BY rowid"),
            # TT-21: who added a value to an edited text, and when, is known only here
            "links": _rows(c, "SELECT * FROM links ORDER BY id"),
            # TT-68: rows as stored (the payload is its JSON text)
            "admin_events": _rows(c, "SELECT * FROM admin_events ORDER BY id"),
            **_team_page(c),  # TT-107: the stored team page
        }

    return _in_read_snapshot(conn, build)


def fold_headline(headline: Any, description: Any) -> Any:
    """The description a task keeps once its short line is gone (TT-19).

    The same rule as migration 7 in app/db.py: a non-blank line becomes the
    first line of the description, "<line>\n\n<description>", or the whole
    description when there was none.
    """
    if not isinstance(headline, str) or not headline.strip(" \t\n\r"):
        return description
    if description is None or description == "":
        return headline
    return f"{headline}\n\n{description}"


def _upgrade_6_to_7(image: dict[str, Any]) -> dict[str, Any]:
    """Migration 7: `tasks.headline` is folded into the description and dropped."""
    tasks: list[dict[str, Any]] = []
    for row in image.get("tasks", []):
        task = dict(row)
        if "headline" in task:
            task["description"] = fold_headline(task.pop("headline"), task.get("description"))
        tasks.append(task)
    return {**image, "tasks": tasks}


def _upgrade_9_to_10(image: dict[str, Any]) -> dict[str, Any]:
    """Migration 10: every task gets its `position`, as the migration's backfill
    numbers them: 10, 20, 30 ... per board and level, in creation order
    (`created_at`, then `id`). The caller's image is not changed."""
    tasks = [dict(row) for row in image.get("tasks", [])]
    levels: dict[tuple[Any, Any], list[dict[str, Any]]] = {}
    for task in tasks:
        levels.setdefault((task.get("board_id"), task.get("parent_id")), []).append(task)
    for level in levels.values():
        level.sort(key=lambda task: (str(task.get("created_at") or ""), task.get("id") or 0))
        for index, task in enumerate(level, start=1):
            task["position"] = 10 * index
    return {**image, "tasks": tasks}


def _upgrade_19_to_20(image: dict[str, Any]) -> dict[str, Any]:
    """Migration 20 (TT-38a): the statuses, as the migration leaves them: the four
    built-ins (ids 1-4, positions 10-40, `Done` the one that closes), then every other
    status the image's tasks hold (none expected) as an open `cool-gray` one of the
    team's, by name. Stamped with the image's time. The caller's image is not changed."""
    stamp = image.get("exported_at") or now_iso()
    rows: list[dict[str, Any]] = [
        {
            "id": index,
            "name": name,
            "color": BUILTIN_COLORS[name],
            "closes": int(name == DONE_STATUS),
            "builtin": 1,
            "position": 10 * index,
            "created_by": None,
            "created_at": stamp,
        }
        for index, name in enumerate(STATUSES, start=1)
    ]
    held = {task.get("status") for task in image.get("tasks", [])}
    others = sorted(name for name in held if isinstance(name, str) and name not in STATUSES)
    for index, name in enumerate(others, start=len(STATUSES) + 1):
        rows.append(
            {
                "id": index,
                "name": name,
                "color": "cool-gray",
                "closes": 0,
                "builtin": 0,
                "position": 10 * index,
                "created_by": None,
                "created_at": stamp,
            }
        )
    return {**image, "statuses": rows}


def _upgrade_20_to_21(image: dict[str, Any]) -> dict[str, Any]:
    """Migration 21 (TT-67): every person's notifications go to Telegram
    (`users.notify_outlets`, the migration's default), and nobody has a Teams chat (no
    `teams_links`). The outbox the migration rebuilt is not in any image. The caller's
    image is not changed."""
    users = [
        {**row, "notify_outlets": row.get("notify_outlets", "telegram")}
        for row in image.get("users", [])
    ]
    return {**image, "users": users, "teams_links": list(image.get("teams_links", []))}


def _upgrade_done_blue(image: dict[str, Any]) -> dict[str, Any]:
    """Migration DONE_BLUE_MIGRATION: the built-in `Done` wears its colour of today. The
    caller's image is not changed."""
    statuses = [
        {**row, "color": BUILTIN_COLORS[DONE_STATUS]}
        if row.get("name") == DONE_STATUS and row.get("builtin")
        else dict(row)
        for row in image.get("statuses", [])
    ]
    return {**image, "statuses": statuses}


def _repeating(name: object) -> bool:
    """The name is "repeating" in some ASCII case (migration 22's `lower(name)`)."""
    return isinstance(name, str) and name.isascii() and name.lower() == "repeating"


def _upgrade_21_to_22(image: dict[str, Any]) -> dict[str, Any]:
    """Migration 22 (TT-75): the fifth built-in, `Repeating`, as the migration leaves the
    list. A status of the team's named so in any ASCII case steps aside when it closes
    ("<name> (closing)") or is adopted when it is open (renamed `Repeating`, indigo,
    built-in, at Not Started's position + 5), its tasks following either way; else the
    row is added with the next id at Not Started's position + 5, stamped with the image's
    time. The caller's image is not changed."""
    statuses = [dict(row) for row in image.get("statuses", [])]
    anchor = next((int(row["position"]) for row in statuses if row.get("name") == STATUSES[0]), 10)
    renamed: dict[str, str] = {}
    for row in statuses:
        if _repeating(row.get("name")) and row.get("closes"):
            renamed[str(row["name"])] = f"{row['name']} (closing)"
            row["name"] = renamed[str(row["name"])]
    for row in statuses:
        if _repeating(row.get("name")) and not row.get("closes"):
            renamed[str(row["name"])] = REPEATING_STATUS
            row.update(
                name=REPEATING_STATUS,
                color=BUILTIN_COLORS[REPEATING_STATUS],
                builtin=1,
                position=anchor + 5,
            )
    if not any(row.get("name") == REPEATING_STATUS for row in statuses):
        statuses.append(
            {
                "id": max((int(row["id"]) for row in statuses), default=0) + 1,
                "name": REPEATING_STATUS,
                "color": BUILTIN_COLORS[REPEATING_STATUS],
                "closes": 0,
                "builtin": 1,
                "position": anchor + 5,
                "created_by": None,
                "created_at": image.get("exported_at") or now_iso(),
            }
        )
    tasks = [
        {**row, "status": renamed[row["status"]]} if row.get("status") in renamed else row
        for row in image.get("tasks", [])
    ]
    return {**image, "statuses": statuses, "tasks": tasks}


def _upgrade_26_to_27(image: dict[str, Any]) -> dict[str, Any]:
    """Migration BOARDS_ADMIN_MIGRATION (TT-104): each board's `position` (id * 10) and
    `shows_load` (1 on `herman`), as the migration leaves them. The caller's image is not
    changed."""
    boards = [
        {
            **row,
            "position": int(row["id"]) * 10,
            "shows_load": 1 if row.get("slug") == "herman" else 0,
        }
        for row in image.get("boards", [])
    ]
    return {**image, "boards": boards}


# What each migration did to the image tables, as a function from an image at
# version N to one at N + 1. Migration 6 only added `bot_wizard`, which the
# image leaves out, so a version 5 image is already a version 6 one. Migration
# 8 added the nullable `tasks.parent_id`: a task row without it restores as a
# top-level task, so a version 7 image is already a version 8 one. Migration
# 9 added the nullable `users.lang` / `users.telegram_lang` (a user row without
# them restores with no language chosen: the bot asks again once) and the
# `bot_language` table, which the image leaves out; so a version 8 image is
# already a version 9 one. Migration 10 (TT-26) added `tasks.position`:
# `_upgrade_9_to_10` numbers the tasks as the migration's backfill did.
# Migration 11 (TT-14) added `users.avatar_updated_at` (nullable) and
# `users.has_avatar` (default 0): a user row without them restores with no
# photo, which is what a restore gives every user anyway (see
# `restore_image`); so a version 10 image is already a version 11 one.
# Migration 12 (TT-06) added `monday_map`: an image without it restores
# with an empty map, so a version 11 image is already a version 12 one (a
# re-run of the Monday import after such a restore would find no links and
# create the tasks again: restore an image written after the import).
# Migration 13 (TT-29) rebuilt `tasks` and `comments` with AUTOINCREMENT and
# the same columns, so a version 12 image is already a version 13 one. The
# image has no `sqlite_sequence`: the explicit ids of a restore lift it to the
# highest restored id (an id deleted before the backup and above every row it
# kept can be handed out once more after a restore; docs/DECISIONS.md, Data model).
# Migration 14 (TT-42) added `tasks.revision` (default 1: a task restored from
# an older image starts counting again at 1), the nullable
# `users.bot_blocked_at`, and two tables the image leaves out
# (`idempotency_keys`, `notification_deliveries`: short-lived bookkeeping, like
# `bot_wizard`), so a version 13 image is already a version 14 one. Migration 15
# (TT-61) added `login_links.next` and `login_intents`, neither in the image
# (login links never were), so a version 14 image is already a version 15 one.
# Migration 16 (TT-35) added `mentions` and stored the rows of the texts already
# there; an image without the table (version 15 or older) restores its texts and
# `restore_image` stores their rows the same way, silently (app/mentions.py
# `backfill_mentions`), so a version 15 image is already a version 16 one. Migration 17
# (TT-21) added `links`, the link index, and stored the rows of the texts already there;
# an image without the table (version 16 or older) restores its texts and `restore_image`
# stores their rows the same way (app/links.py `backfill_links`: a description's values
# are its creator's at its creation, a comment's its author's at its time; who added a
# value to an edited description later is not in such an image), so a version 16 image
# is already a version 17 one. Migration 18 (TT-68) added `admin_events`, the trail of the
# admin acts: an image without it restores with an empty trail (the acts before the image
# was written are not in it), so a version 17 image is already a version 18 one. Migration
# 19 (TT-20a) added `attachments`: an image without it restores with no files, so a
# version 18 image is already a version 19 one. Migration 20 (TT-38a) added `statuses`
# and its seed: `_upgrade_19_to_20` gives an older image the rows the migration would
# have left (the tasks' statuses must be names of the list: the triggers). Migration
# 21 (TT-67) rebuilt the outbox (not in the image), added `users.notify_outlets` and
# `teams_links`: `_upgrade_20_to_21` puts every person on Telegram and links nobody.
# Migration 22 (TT-75) added the fifth built-in status, `Repeating`: `_upgrade_21_to_22`
# gives an older image the list the migration would have left (a v19 image gets the
# four from `_upgrade_19_to_20`, which stays frozen, then this adds the fifth).
# Migration 23 (TT-77) added `task_links`, the tasks' blocked_by: an image without it
# restores with no links, so a version 22 image is already a version 23 one.
# Migration DIGEST_MIGRATION (TT-79) added `notification_deliveries.digest`: the outbox is
# not in the image, so the image before it is already one after it.
# Migration PRIVATE_MIGRATION (TT-93) added `boards.private` (default 0) and
# `board_viewers`: an older image restores with every board public.
# Migration MICROSOFT_MIGRATION (TT-102) added `microsoft_links` and the `attached` admin
# act: an older image restores with nobody linked.
# Migration BOARDS_ADMIN_MIGRATION (TT-104) added the boards' order and load flag:
# `_upgrade_26_to_27` gives an older image's boards what the migration would have.
# Migration TEAM_PAGE_MIGRATION (TT-107) added `team_page`: an older image restores with
# nothing stored (the team file answers).
# Migration DONE_BLUE_MIGRATION recoloured the built-in `Done`: `_upgrade_done_blue` gives
# an older image's row the same colour.
# Every migration needs its entry here, whatever the image
# carries: the chain stops at the first missing one and no older image restores.
# Images older than 5 are refused: migration 5 rewrote the boards themselves.
IMAGE_UPGRADES: dict[int, Callable[[dict[str, Any]], dict[str, Any]]] = {
    5: lambda image: image,
    6: _upgrade_6_to_7,
    7: lambda image: image,
    8: lambda image: image,
    9: _upgrade_9_to_10,
    10: lambda image: image,
    11: lambda image: image,
    12: lambda image: image,
    13: lambda image: image,
    14: lambda image: image,
    15: lambda image: image,
    16: lambda image: image,
    17: lambda image: image,
    18: lambda image: image,
    19: _upgrade_19_to_20,
    20: _upgrade_20_to_21,
    21: _upgrade_21_to_22,
    22: lambda image: image,
    DIGEST_MIGRATION - 1: lambda image: image,
    PRIVATE_MIGRATION - 1: lambda image: image,
    MICROSOFT_MIGRATION - 1: lambda image: image,
    BOARDS_ADMIN_MIGRATION - 1: _upgrade_26_to_27,
    TEAM_PAGE_MIGRATION - 1: lambda image: image,
    DONE_BLUE_MIGRATION - 1: _upgrade_done_blue,
}

# The image tables a migration seeds (5: the boards; 20, TT-38a: the four statuses; 22,
# TT-75: the fifth): a restore replaces their rows with the image's.
SEEDED_TABLES: tuple[str, ...] = ("boards", "statuses")

# A restore brings no photo files (the image only names them): every user comes
# back without one and the bot fetches it again at their next message.
_NO_PHOTO: dict[str, Any] = {"has_avatar": 0, "avatar_updated_at": None}


def upgrade_image(image: dict[str, Any], target: int) -> dict[str, Any]:
    """The image brought up to schema `target`; ValueError when that is not possible."""
    version = image.get("schema_version")
    if not isinstance(version, int) or isinstance(version, bool):
        raise ValueError(f"backup schema_version {version!r} does not match the DB ({target})")
    upgraded = image
    while version < target and version in IMAGE_UPGRADES:
        upgraded = IMAGE_UPGRADES[version](upgraded)
        version += 1
    if version != target:
        raise ValueError(
            f"backup schema_version {image.get('schema_version')!r} does not match "
            f"the DB ({target}) and cannot be upgraded to it"
        )
    return {**upgraded, "schema_version": target}


def restore_image(
    conn: sqlite3.Connection, image: dict[str, Any], files_dir: Path | None = None
) -> dict[str, int]:
    """Load a backup image into a freshly migrated DB.

    Every image table must be empty except `boards` and `statuses`: migration 5 seeds
    the Monday boards and migrations 20 and 22 the five built-in statuses (TT-38a, TT-75),
    and with nothing else in the DB those rows are replaced by the image's own (an image
    from before migration 20 brings the four, `_upgrade_19_to_20`, one from before 22 the
    fifth, `_upgrade_21_to_22`). Run it before the app
    starts on that DATA_DIR (the startup seed fills the allowlist from the environment).
    An image from
    an older schema is upgraded first (`IMAGE_UPGRADES`: e.g. one written
    before TT-19 has its tasks' short line folded into the description, as
    migration 7 does). Column names are checked against the live schema, never
    taken on trust from the file. Subtasks (`parent_id`, TT-15) are inserted
    after every top-level task, whatever order the file lists them in. Every
    task keeps the `position` the image carries (TT-26), so the manual order
    survives the round trip. Users come back without a photo (`has_avatar` 0,
    `avatar_updated_at` null, TT-14): the files are not in the image, the bot
    fetches them again. An image without `mentions` (written before migration 16)
    gets the rows of its texts stored as migration 16 stores them (TT-35); the count
    says how many. So does an image without `links` (before migration 17, TT-21: the
    link index rebuilt from the texts). Returns the number of rows restored per table.
    The search's FTS5 index is not in the image: the next startup builds it. TT-20a:
    with `files_dir` (the volume's `DATA_DIR/files`), `attachments_without_file` counts
    the live files whose bytes are not there (an image restored on a new volume: the
    rows come back, the bytes do not; those files answer 404).
    """
    rebuild_mentions = "mentions" not in image
    rebuild_links = "links" not in image
    image = upgrade_image(image, schema_version(conn))
    counts: dict[str, int] = {}
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        for table in IMAGE_TABLES:
            if table in SEEDED_TABLES:
                continue
            if conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]:
                raise ValueError(f"table {table} is not empty; restore needs a fresh DB")
        conn.execute("DELETE FROM boards")  # only the migration's seed: no task refers to it
        # TT-38a: the seeded built-ins, the same way (no task yet: the in-use trigger passes)
        conn.execute("DELETE FROM statuses")
        for table in IMAGE_TABLES:
            known = {row["name"] for row in conn.execute(f"PRAGMA table_info({table})")}
            rows: list[dict[str, Any]] = image.get(table, [])
            if table == "tasks":
                # Parents before subtasks (a stable sort keeps the id order otherwise):
                # a subtask row must find its parent already there.
                rows = sorted(rows, key=lambda task: task.get("parent_id") is not None)
            for row in rows:
                unknown = set(row) - known
                if unknown:
                    raise ValueError(f"{table}: unknown columns {sorted(unknown)}")
                values = dict(row)
                if table == "users":
                    values.update((k, v) for k, v in _NO_PHOTO.items() if k in values)
                if table == "events" and not isinstance(values.get("payload"), str):
                    values["payload"] = json.dumps(values.get("payload") or {}, ensure_ascii=False)
                columns = ", ".join(values)
                marks = ", ".join("?" for _ in values)
                conn.execute(
                    f"INSERT INTO {table} ({columns}) VALUES ({marks})", list(values.values())
                )
            counts[table] = len(rows)
        if rebuild_mentions:
            counts["mentions"] = backfill_mentions(conn)
        if rebuild_links:
            counts["links"] = backfill_links(conn)
    if files_dir is not None:
        live = conn.execute("SELECT id FROM attachments WHERE deleted_at IS NULL").fetchall()
        counts["attachments_without_file"] = sum(
            1 for row in live if not (files_dir / str(int(row[0]))).is_file()
        )
    return counts


def backup_path(backups_dir: Path, day: date) -> Path:
    return backups_dir / f"tasks-{day.isoformat()}.json"


def rotate_backups(backups_dir: Path, keep: int = BACKUP_KEEP) -> list[Path]:
    """Remove backup files beyond the newest `keep`; return what was removed.

    Only regular files named exactly `tasks-YYYY-MM-DD.json` (ASCII digits) are
    touched; the ISO date in the name makes name order equal date order. This
    is the rotation the spec asks for (docs/ARCHITECTURE.md, Deploy): the volume
    must not grow without bound.
    """
    if not backups_dir.is_dir():
        return []
    files = sorted(
        p for p in backups_dir.iterdir() if BACKUP_NAME_RE.fullmatch(p.name) and p.is_file()
    )
    stale = files[:-keep] if keep > 0 else files
    for path in stale:
        path.unlink()
        log.info("backup rotated out: %s", path.name)
    return stale


def _write_image(settings: Settings, target: Path) -> None:
    """The full image of the DB, written atomically (a temp file, then a rename)."""
    conn = connect(settings.db_path)
    try:
        data = backup_image(conn)
    finally:
        conn.close()
    data["avatars"] = avatar_names(settings.avatars_dir)  # names only (TT-14)
    settings.backups_dir.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(target.name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(target)
    log.info("backup written: %s", target)


def write_backup(settings: Settings, day: date | None = None) -> Path:
    """Write today's (or `day`'s) backup image atomically, then rotate. Returns the file."""
    day = day or datetime.now(UTC).date()
    target = backup_path(settings.backups_dir, day)
    _write_image(settings, target)
    rotate_backups(settings.backups_dir, settings.backups_keep)
    return target


def write_manual_backup(settings: Settings, now: datetime | None = None) -> Path:
    """A full image taken on demand (`POST /api/admin/backup`, an admin's or the import
    night's bearer, and scripts/admin.py `import` before it applies a plan).

    Named `manual-YYYY-MM-DDTHHMMSSZ.json` (UTC; `-2`, `-3` ... when that second
    is taken), so neither the nightly job nor a restart's startup backup, which
    both write the day's `tasks-YYYY-MM-DD.json`, overwrites it; rotation does
    not touch it either (it keeps only its own names). Returns the file.
    """
    moment = (now or datetime.now(UTC)).astimezone(UTC)
    stem = f"manual-{moment.strftime('%Y-%m-%dT%H%M%SZ')}"
    settings.backups_dir.mkdir(parents=True, exist_ok=True)
    target = settings.backups_dir / f"{stem}.json"
    suffix = 2
    while target.exists():
        target = settings.backups_dir / f"{stem}-{suffix}.json"
        suffix += 1
    _write_image(settings, target)
    return target


def seconds_until_next_run(now: datetime, at: time = BACKUP_AT) -> float:
    """Seconds from `now` (aware) to the next `at` UTC, always > 0."""
    now = now.astimezone(UTC)
    target = datetime.combine(now.date(), at, tzinfo=UTC)
    if target <= now:
        target += timedelta(days=1)
    return (target - now).total_seconds()


async def backup_loop(settings: Settings) -> None:
    """Started by the app lifespan after the startup backup; cancelled at shutdown. After
    each nightly backup the files' sweep and the storage line (TT-20a)."""
    while True:
        await asyncio.sleep(seconds_until_next_run(datetime.now(UTC)))
        try:
            await asyncio.to_thread(write_backup, settings)
        except Exception:
            log.exception("nightly backup failed")
        try:
            await asyncio.to_thread(after_backup, settings)
        except Exception:
            log.exception("the files' sweep failed")
