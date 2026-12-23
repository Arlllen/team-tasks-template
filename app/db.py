"""SQLite storage: connection, versioned migrations, idempotent seed.

stdlib `sqlite3` only. Timestamps are ISO-8601 UTC text with a `Z` suffix and
a fixed width, so string comparison orders them correctly.
"""

from __future__ import annotations

import logging
import sqlite3
import time
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import TypeGuard

from app.config import Settings

log = logging.getLogger(__name__)

TIMESTAMP_FORMAT = "%Y-%m-%dT%H:%M:%SZ"

# The `PRAGMA synchronous` every connection sets; None keeps SQLite's default (FULL, a
# disk flush per commit). The tests set "OFF" (tests/conftest.py): their DBs are thrown away.
SYNCHRONOUS: str | None = None

# SQLite INTEGER is signed 64-bit; ids outside this range cannot exist in any table.
MAX_ROW_ID = 2**63 - 1


def is_row_id(value: object) -> TypeGuard[int]:
    """A JSON integer (not a bool) that SQLite can hold as a row id (1..2**63-1)."""
    return isinstance(value, int) and not isinstance(value, bool) and 0 < value <= MAX_ROW_ID


def to_iso(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime(TIMESTAMP_FORMAT)


def now_iso() -> str:
    return to_iso(datetime.now(UTC))


def _casefold(value: str | None) -> str | None:
    return value.casefold() if value is not None else None


def connect(
    path: Path, factory: type[sqlite3.Connection] = sqlite3.Connection
) -> sqlite3.Connection:
    """Open the DB with WAL, foreign keys and Row access.

    `check_same_thread=False` because FastAPI may run a request's dependency and
    its endpoint on different threadpool threads; a connection is still used by
    one request at a time. `casefold()` is exposed to SQL so case-insensitive
    search works for Cyrillic too (SQLite's LIKE/NOCASE fold ASCII only).
    `factory` is the connection class (the MCP dry run's rolls back, TT-45).
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=10, check_same_thread=False, factory=factory)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=10000")
    _ensure_wal(conn)
    if SYNCHRONOUS is not None:
        conn.execute(f"PRAGMA synchronous={SYNCHRONOUS}")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.create_function("casefold", 1, _casefold, deterministic=True)
    return conn


def _ensure_wal(conn: sqlite3.Connection, wait_seconds: float = 10.0) -> None:
    """Switch a DB to WAL once; WAL is persistent, so later connections just check.

    Switching needs an exclusive lock, and SQLite answers "database is locked"
    at once (no busy handler) when another connection opened the same brand-new
    file at the same moment - e.g. the server and scripts/admin.py starting
    together on an empty DATA_DIR. So the switch is retried for a short while.
    """
    deadline = time.monotonic() + wait_seconds
    while True:
        try:
            mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
            if str(mode).lower() == "wal":
                return
            conn.execute("PRAGMA journal_mode=WAL")
            return
        except sqlite3.OperationalError as exc:
            if "locked" not in str(exc).lower() or time.monotonic() > deadline:
                raise
            time.sleep(0.05)


# Append-only: never edit a released migration, add a new one.
MIGRATIONS: list[str] = [
    # 1: initial schema
    """
    CREATE TABLE users (
        id INTEGER PRIMARY KEY,
        telegram_id INTEGER UNIQUE,
        phone TEXT UNIQUE,
        name TEXT NOT NULL,
        username TEXT,
        role TEXT NOT NULL DEFAULT 'member' CHECK (role IN ('admin', 'member')),
        state TEXT NOT NULL DEFAULT 'pending'
            CHECK (state IN ('pending', 'active', 'disabled')),
        created_at TEXT NOT NULL
    );
    CREATE TABLE allowlist (
        phone TEXT PRIMARY KEY,
        note TEXT,
        added_by INTEGER REFERENCES users(id),
        created_at TEXT NOT NULL
    );
    CREATE TABLE boards (
        id INTEGER PRIMARY KEY,
        slug TEXT NOT NULL UNIQUE,
        name TEXT NOT NULL,
        created_at TEXT NOT NULL
    );
    CREATE TABLE tasks (
        id INTEGER PRIMARY KEY,
        board_id INTEGER NOT NULL REFERENCES boards(id),
        title TEXT NOT NULL,
        headline TEXT,
        description TEXT,
        status TEXT NOT NULL,
        assignee_id INTEGER REFERENCES users(id),
        creator_id INTEGER NOT NULL REFERENCES users(id),
        deadline TEXT,
        label TEXT,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        closed_at TEXT
    );
    CREATE INDEX idx_tasks_board_status ON tasks(board_id, status);
    CREATE INDEX idx_tasks_assignee ON tasks(assignee_id);
    CREATE TABLE comments (
        id INTEGER PRIMARY KEY,
        task_id INTEGER NOT NULL REFERENCES tasks(id),
        author_id INTEGER NOT NULL REFERENCES users(id),
        body TEXT NOT NULL,
        created_at TEXT NOT NULL
    );
    CREATE INDEX idx_comments_task ON comments(task_id);
    CREATE TABLE events (
        id INTEGER PRIMARY KEY,
        task_id INTEGER NOT NULL REFERENCES tasks(id),
        actor_id INTEGER REFERENCES users(id),
        type TEXT NOT NULL,
        payload TEXT NOT NULL DEFAULT '{}',
        created_at TEXT NOT NULL,
        notified_at TEXT
    );
    CREATE INDEX idx_events_task ON events(task_id);
    CREATE TABLE sessions (
        id INTEGER PRIMARY KEY,
        token_hash TEXT NOT NULL UNIQUE,
        user_id INTEGER NOT NULL REFERENCES users(id),
        created_at TEXT NOT NULL,
        expires_at TEXT NOT NULL
    );
    CREATE TABLE login_links (
        token_hash TEXT PRIMARY KEY,
        user_id INTEGER NOT NULL REFERENCES users(id),
        created_at TEXT NOT NULL,
        expires_at TEXT NOT NULL,
        used_at TEXT
    );
    CREATE TABLE api_tokens (
        id INTEGER PRIMARY KEY,
        token_hash TEXT NOT NULL UNIQUE,
        user_id INTEGER NOT NULL REFERENCES users(id),
        label TEXT NOT NULL,
        created_at TEXT NOT NULL,
        last_used_at TEXT,
        revoked_at TEXT
    );
    """,
    # 2: per-user notification mode (TT-03, bot command /notify)
    """
    ALTER TABLE users ADD COLUMN notify_mode TEXT NOT NULL DEFAULT 'mine'
        CHECK (notify_mode IN ('mine', 'all', 'off'));
    """,
    # 3: a task has a creator and a LIST of assignees (2026-09-23). The single
    # tasks.assignee_id is copied into task_assignees (added_at = the task's last
    # `assigned` event, else its creation time) and then dropped.
    """
    CREATE TABLE task_assignees (
        task_id INTEGER NOT NULL REFERENCES tasks(id),
        user_id INTEGER NOT NULL REFERENCES users(id),
        added_at TEXT NOT NULL,
        PRIMARY KEY (task_id, user_id)
    );
    CREATE INDEX idx_task_assignees_user ON task_assignees(user_id);
    INSERT INTO task_assignees (task_id, user_id, added_at)
        SELECT t.id, t.assignee_id, coalesce(
            (SELECT max(e.created_at) FROM events e
             WHERE e.task_id = t.id AND e.type = 'assigned'),
            t.created_at)
        FROM tasks t WHERE t.assignee_id IS NOT NULL;
    DROP INDEX idx_tasks_assignee;
    ALTER TABLE tasks DROP COLUMN assignee_id;
    """,
    # 4: allowlist entries have a kind: an E.164 phone or a Telegram username
    # (lower-case, no '@'). The table is rebuilt; old rows become kind 'phone'.
    """
    CREATE TABLE allowlist_v4 (
        kind TEXT NOT NULL CHECK (kind IN ('phone', 'username')),
        value TEXT NOT NULL,
        note TEXT,
        added_by INTEGER REFERENCES users(id),
        created_at TEXT NOT NULL,
        PRIMARY KEY (kind, value)
    );
    INSERT INTO allowlist_v4 (kind, value, note, added_by, created_at)
        SELECT 'phone', phone, note, added_by, created_at FROM allowlist;
    DROP TABLE allowlist;
    ALTER TABLE allowlist_v4 RENAME TO allowlist;
    """,
    # 5 (TT-11): several boards. The first-boot board `questera` goes when it holds no
    # tasks (an old database's), then the instance's boards are seeded by code right after
    # this script (`BOARDS_MIGRATION`, SEED_BOARDS; INSERT OR IGNORE keeps a slug that
    # exists). A database past 5 never runs it again.
    """
    DELETE FROM boards WHERE slug = 'questera'
        AND NOT EXISTS (SELECT 1 FROM tasks t WHERE t.board_id = boards.id);
    """,
    # 6 (TT-12): the bot's /new wizard keeps one draft per user (a random draft
    # id that every button of the draft carries, the current step and the answers
    # so far as JSON), so a redeploy half-way loses nothing. The bot drops drafts
    # untouched for 24 hours. Not part of the backup image.
    """
    CREATE TABLE bot_wizard (
        user_id INTEGER PRIMARY KEY REFERENCES users(id),
        draft_id TEXT NOT NULL,
        step TEXT NOT NULL,
        data TEXT NOT NULL DEFAULT '{}',
        updated_at TEXT NOT NULL
    );
    """,
    # 7 (TT-19): the owner dropped the task's short line (2026-09-23): a task is
    # title + description. A non-empty value becomes the first line of the
    # description ("<line>\n\n<description>", or the line alone when there is
    # no description), then the column goes. app/backup.py folds old backup
    # images the same way (`fold_headline`).
    """
    UPDATE tasks SET description = CASE
            WHEN description IS NULL OR description = '' THEN headline
            ELSE headline || char(10) || char(10) || description
        END
        WHERE headline IS NOT NULL AND trim(headline, char(32, 9, 10, 13)) != '';
    ALTER TABLE tasks DROP COLUMN headline;
    """,
    # 8 (TT-15): subtasks, one level (owner decision 2026-09-23). A subtask is a
    # task with a parent: deleting the parent deletes it (app/tasks.py deletes
    # the subtasks' comments, events and assignees first, which have no cascade).
    # A CHECK cannot look at another row, so the rest of the rule lives in two
    # triggers, behind the API's own `bad_parent` check: the parent exists, is
    # top-level and is on the subtask's board; a task that has subtasks cannot
    # become one, and cannot leave its subtasks on another board.
    """
    ALTER TABLE tasks ADD COLUMN parent_id INTEGER
        REFERENCES tasks(id) ON DELETE CASCADE
        CHECK (parent_id IS NULL OR parent_id <> id);
    CREATE INDEX idx_tasks_parent ON tasks(parent_id);
    CREATE TRIGGER tasks_subtask_insert BEFORE INSERT ON tasks
        WHEN NEW.parent_id IS NOT NULL
    BEGIN
        SELECT RAISE(ABORT, 'bad_parent: the parent must be a top-level task on the same board')
        WHERE NOT EXISTS (
            SELECT 1 FROM tasks p
            WHERE p.id = NEW.parent_id AND p.parent_id IS NULL AND p.board_id = NEW.board_id
        );
    END;
    CREATE TRIGGER tasks_subtask_update BEFORE UPDATE OF parent_id, board_id ON tasks
    BEGIN
        SELECT RAISE(ABORT, 'bad_parent: the parent must be a top-level task on the same board')
        WHERE NEW.parent_id IS NOT NULL AND NOT EXISTS (
            SELECT 1 FROM tasks p
            WHERE p.id = NEW.parent_id AND p.parent_id IS NULL AND p.board_id = NEW.board_id
        );
        SELECT RAISE(ABORT, 'bad_parent: a task with subtasks cannot become a subtask')
        WHERE NEW.parent_id IS NOT NULL
            AND EXISTS (SELECT 1 FROM tasks c WHERE c.parent_id = NEW.id);
        SELECT RAISE(ABORT, 'bad_parent: subtasks stay on their parent''s board')
        WHERE EXISTS (
            SELECT 1 FROM tasks c WHERE c.parent_id = NEW.id AND c.board_id <> NEW.board_id
        );
    END;
    """,
    # 9 (TT-24): the bot speaks the person's language (owner, 2026-09-24).
    # `users.lang` is the explicit choice (the language question at first
    # contact, or /language), NULL until made; `users.telegram_lang` is the last
    # `language_code` Telegram reported, the fallback until a choice exists.
    # `bot_language` is per Telegram account, users row or not: `asked_at`
    # records that the language question was shown (an existing user sees it
    # once), and `lang` keeps the choice of someone who has no users row yet
    # (a stranger at the gate); app/bot/access.py copies it into `users.lang`
    # when the row appears. Not part of the backup image, like `bot_wizard`.
    """
    ALTER TABLE users ADD COLUMN lang TEXT CHECK (lang IN ('en', 'uk', 'ru'));
    ALTER TABLE users ADD COLUMN telegram_lang TEXT;
    CREATE TABLE bot_language (
        telegram_id INTEGER PRIMARY KEY,
        lang TEXT CHECK (lang IN ('en', 'uk', 'ru')),
        asked_at TEXT,
        updated_at TEXT NOT NULL
    );
    """,
    # 10 (TT-26): a manual order of tasks (owner, 2026-09-24). `position` orders
    # a LEVEL: the top-level tasks of one board, or the subtasks of one parent.
    # The backfill numbers each level 10, 20, 30 ... in creation order
    # (`created_at`, then `id`). A row inserted without a position (the column
    # default 0) is put at the bottom of its level by the trigger: app/tasks.py
    # relies on it for every new task and subtask, and so does any script that
    # writes plain INSERTs. Every position the app writes is >= 1, so 0 always
    # means "not placed yet". Reordering (app/ordering.py) writes no events.
    """
    ALTER TABLE tasks ADD COLUMN position INTEGER NOT NULL DEFAULT 0;
    UPDATE tasks SET position = ordered.position
    FROM (
        SELECT id, 10 * row_number() OVER (
            PARTITION BY board_id, parent_id ORDER BY created_at, id
        ) AS position
        FROM tasks
    ) AS ordered
    WHERE ordered.id = tasks.id;
    CREATE TRIGGER tasks_position_insert AFTER INSERT ON tasks
        WHEN NEW.position = 0
    BEGIN
        UPDATE tasks SET position = 10 + (
            SELECT coalesce(max(o.position), 0) FROM tasks o
            WHERE o.board_id = NEW.board_id AND o.parent_id IS NEW.parent_id AND o.id <> NEW.id
        )
        WHERE id = NEW.id;
    END;
    """,
    # 11 (TT-14): assignee photos from Telegram. `avatar_updated_at` is the last
    # time the bot asked Telegram for the person's profile photo, found or not
    # (the bot asks once a day, every ten minutes while it has no photo,
    # app/bot/avatars.py); `has_avatar` says
    # that `DATA_DIR/avatars/<id>.jpg` holds one now, so the API can say so
    # (`has_avatar` on a User and on a task's people) without touching the disk.
    """
    ALTER TABLE users ADD COLUMN avatar_updated_at TEXT;
    ALTER TABLE users ADD COLUMN has_avatar INTEGER NOT NULL DEFAULT 0
        CHECK (has_avatar IN (0, 1));
    """,
    # 12 (TT-06): the Monday import keeps the link between a Monday id and the
    # row it became, so a re-run updates instead of duplicating (app/importer.py).
    # `kind` names the table (`user` -> users, `task` -> tasks, `comment` ->
    # comments); `monday_id` is Monday's id as text (a person, an item or
    # subitem, an update or reply). `local_id` 0 is a tombstone: the imported
    # task was deleted in the tracker (app/tasks.py `delete_task`), and a re-run
    # leaves it deleted. No foreign key: one column points into three tables.
    """
    CREATE TABLE monday_map (
        kind TEXT NOT NULL CHECK (kind IN ('user', 'task', 'comment')),
        monday_id TEXT NOT NULL,
        local_id INTEGER NOT NULL,
        PRIMARY KEY (kind, monday_id)
    );
    """,
    # 13 (TT-29): ids are never handed out twice (UX round 1, 2026-09-24). A
    # plain INTEGER PRIMARY KEY takes max(id) + 1, so deleting the newest task
    # gave its id to the next one, and every link to it (Telegram `?task=`, the
    # bot's buttons, an agent's notes) pointed at a stranger. `tasks` and
    # `comments` are rebuilt with AUTOINCREMENT by the SQLite ALTER TABLE
    # procedure: create new_X, copy, drop X, rename new_X to X. Never rename the
    # live table away first: SQLite would rewrite the other tables' foreign keys
    # to the old name. Foreign keys are OFF for it (`FOREIGN_KEYS_OFF` below).
    # Each CREATE TABLE is the schema 12 `sqlite_master.sql` word for word plus
    # AUTOINCREMENT (ADD COLUMN appended `parent_id` and `position` after the
    # closing line, hence the leading comma); the indexes and the three triggers
    # are migrations 1, 8 and 10 verbatim. `sqlite_sequence` starts at the
    # highest id anything still holds (the rows, their references, the Monday
    # map, `comment_added` payloads), not just max(id). An id deleted before
    # this migration and above all of those can be handed out once more
    # (docs/DECISIONS.md, Data model). `users` and `boards` keep plain ids: nothing
    # deletes them.
    """
    CREATE TABLE new_tasks (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        board_id INTEGER NOT NULL REFERENCES boards(id),
        title TEXT NOT NULL,
        description TEXT,
        status TEXT NOT NULL,
        creator_id INTEGER NOT NULL REFERENCES users(id),
        deadline TEXT,
        label TEXT,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        closed_at TEXT
    , parent_id INTEGER
        REFERENCES tasks(id) ON DELETE CASCADE
        CHECK (parent_id IS NULL OR parent_id <> id), position INTEGER NOT NULL DEFAULT 0);
    INSERT INTO new_tasks (id, board_id, title, description, status, creator_id, deadline,
            label, created_at, updated_at, closed_at, parent_id, position)
        SELECT id, board_id, title, description, status, creator_id, deadline,
            label, created_at, updated_at, closed_at, parent_id, position
        FROM tasks;
    DROP TABLE tasks;
    ALTER TABLE new_tasks RENAME TO tasks;
    CREATE INDEX idx_tasks_board_status ON tasks(board_id, status);
    CREATE INDEX idx_tasks_parent ON tasks(parent_id);
    CREATE TRIGGER tasks_subtask_insert BEFORE INSERT ON tasks
        WHEN NEW.parent_id IS NOT NULL
    BEGIN
        SELECT RAISE(ABORT, 'bad_parent: the parent must be a top-level task on the same board')
        WHERE NOT EXISTS (
            SELECT 1 FROM tasks p
            WHERE p.id = NEW.parent_id AND p.parent_id IS NULL AND p.board_id = NEW.board_id
        );
    END;
    CREATE TRIGGER tasks_subtask_update BEFORE UPDATE OF parent_id, board_id ON tasks
    BEGIN
        SELECT RAISE(ABORT, 'bad_parent: the parent must be a top-level task on the same board')
        WHERE NEW.parent_id IS NOT NULL AND NOT EXISTS (
            SELECT 1 FROM tasks p
            WHERE p.id = NEW.parent_id AND p.parent_id IS NULL AND p.board_id = NEW.board_id
        );
        SELECT RAISE(ABORT, 'bad_parent: a task with subtasks cannot become a subtask')
        WHERE NEW.parent_id IS NOT NULL
            AND EXISTS (SELECT 1 FROM tasks c WHERE c.parent_id = NEW.id);
        SELECT RAISE(ABORT, 'bad_parent: subtasks stay on their parent''s board')
        WHERE EXISTS (
            SELECT 1 FROM tasks c WHERE c.parent_id = NEW.id AND c.board_id <> NEW.board_id
        );
    END;
    CREATE TRIGGER tasks_position_insert AFTER INSERT ON tasks
        WHEN NEW.position = 0
    BEGIN
        UPDATE tasks SET position = 10 + (
            SELECT coalesce(max(o.position), 0) FROM tasks o
            WHERE o.board_id = NEW.board_id AND o.parent_id IS NEW.parent_id AND o.id <> NEW.id
        )
        WHERE id = NEW.id;
    END;
    CREATE TABLE new_comments (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        task_id INTEGER NOT NULL REFERENCES tasks(id),
        author_id INTEGER NOT NULL REFERENCES users(id),
        body TEXT NOT NULL,
        created_at TEXT NOT NULL
    );
    INSERT INTO new_comments (id, task_id, author_id, body, created_at)
        SELECT id, task_id, author_id, body, created_at FROM comments;
    DROP TABLE comments;
    ALTER TABLE new_comments RENAME TO comments;
    CREATE INDEX idx_comments_task ON comments(task_id);
    DELETE FROM sqlite_sequence WHERE name IN ('tasks', 'comments');
    INSERT INTO sqlite_sequence (name, seq) SELECT 'tasks', max(
        coalesce((SELECT max(id) FROM tasks), 0),
        coalesce((SELECT max(parent_id) FROM tasks), 0),
        coalesce((SELECT max(task_id) FROM comments), 0),
        coalesce((SELECT max(task_id) FROM events), 0),
        coalesce((SELECT max(task_id) FROM task_assignees), 0),
        coalesce((SELECT max(local_id) FROM monday_map WHERE kind = 'task'), 0)
    );
    INSERT INTO sqlite_sequence (name, seq) SELECT 'comments', max(
        coalesce((SELECT max(id) FROM comments), 0),
        coalesce((SELECT max(local_id) FROM monday_map WHERE kind = 'comment'), 0),
        coalesce((SELECT max(
            CASE WHEN json_valid(payload) THEN
                CASE json_type(payload, '$.comment_id')
                    WHEN 'integer' THEN json_extract(payload, '$.comment_id')
                END
            END) FROM events), 0)
    );
    """,
    # 14 (TT-42): safe writes for agents (external review 2026-09-24, A1 A2 A5).
    # `tasks.revision` counts the task's content writes (app/tasks.py bumps it
    # in the same UPDATE; a move or a comment does not): a PATCH that names the
    # revision it read is refused with 409 `stale` when the task moved on.
    # `idempotency_keys` remembers the response of a create per (person, key)
    # for 24 hours, so a retry after a lost answer creates nothing twice.
    # `notification_deliveries` is the outbox: one row per event and
    # recipient, written in the same transaction as the event, retried with
    # backoff by the app's delivery loop (app/events.py). `users.bot_blocked_at`
    # marks a chat Telegram refused with 403 (the bot was blocked); the person's
    # next message to the bot clears it. Plain ADD COLUMN and new tables: no
    # rebuild, the triggers of migration 13 stay. Neither table is in the
    # backup image (short-lived bookkeeping, like `bot_wizard`).
    """
    ALTER TABLE tasks ADD COLUMN revision INTEGER NOT NULL DEFAULT 1;
    ALTER TABLE users ADD COLUMN bot_blocked_at TEXT;
    CREATE TABLE idempotency_keys (
        user_id INTEGER NOT NULL REFERENCES users(id),
        idem_key TEXT NOT NULL,
        request_hash TEXT NOT NULL,
        status INTEGER NOT NULL,
        body TEXT NOT NULL,
        created_at TEXT NOT NULL,
        PRIMARY KEY (user_id, idem_key)
    );
    CREATE INDEX idx_idempotency_keys_created ON idempotency_keys(created_at);
    CREATE TABLE notification_deliveries (
        event_id INTEGER NOT NULL REFERENCES events(id),
        user_id INTEGER NOT NULL REFERENCES users(id),
        attempts INTEGER NOT NULL DEFAULT 0,
        last_error TEXT,
        last_attempt_at TEXT,
        next_attempt_at TEXT,
        claimed_until TEXT,
        delivered_at TEXT,
        failed_at TEXT,
        created_at TEXT NOT NULL,
        PRIMARY KEY (event_id, user_id)
    );
    CREATE INDEX idx_deliveries_pending ON notification_deliveries(next_attempt_at)
        WHERE delivered_at IS NULL AND failed_at IS NULL;
    CREATE INDEX idx_deliveries_user ON notification_deliveries(user_id);
    """,
    # 15 (TT-61): a task link survives sign-in in any browser. `login_intents`
    # keeps where a person without a session wanted to go (a RELATIVE dashboard
    # address, checked by app/login_intents.py `safe_next`) under a short random
    # code that the sign-in button carries into the bot
    # (`t.me/<bot>?start=login_<code>`), for 60 minutes like a login link.
    # `login_links.next` is that address on the link the bot mints from it; the
    # link's POST redirects there. The code grants nothing (it names a place,
    # not a person), so it is stored as it is. Plain ADD COLUMN and a new table:
    # no rebuild, the triggers of migration 13 stay. Neither is in the backup
    # image (login links never were).
    """
    ALTER TABLE login_links ADD COLUMN next TEXT;
    CREATE TABLE login_intents (
        code TEXT PRIMARY KEY,
        next TEXT NOT NULL,
        created_at TEXT NOT NULL,
        expires_at TEXT NOT NULL
    );
    CREATE INDEX idx_login_intents_expires ON login_intents(expires_at);
    """,
    # 16 (TT-35): mentions. `@username` in a comment or a task's description names a
    # teammate (app/mentions.py): one row per text and person, `kind` 'comment' (ref_id a
    # comment id) or 'task' (ref_id a task id, its description), so the write that adds a
    # handle can tell who is NEWLY named and notify them once. `ref_id` points at one of
    # two tables, so it has no foreign key; no foreign-key action anywhere (the TT-29
    # note on FOREIGN_KEYS_OFF): `delete_task` deletes the family's rows itself. A new
    # table: no rebuild, the triggers of migration 13 stay. The rows of the texts already
    # there are stored by the hook in MIGRATION_HOOKS (no event: nobody is notified of an
    # old text). In the backup image.
    """
    CREATE TABLE mentions (
        kind TEXT NOT NULL CHECK (kind IN ('comment', 'task')),
        ref_id INTEGER NOT NULL,
        user_id INTEGER NOT NULL REFERENCES users(id),
        PRIMARY KEY (kind, ref_id, user_id)
    );
    """,
    # 17 (TT-21): the link index. Every link and Monday file name a task's description
    # (`comment_id` null) or a comment holds (app/links.py), with the person and the time
    # of the write that added it: what the search (app/search.py) answers "who sent which
    # link when" from. No foreign-key action (the TT-29 note on FOREIGN_KEYS_OFF):
    # `delete_task` deletes the family's rows itself, before the comments. A new table:
    # no rebuild, the triggers of migration 13 stay. The rows of the texts already there
    # are stored by the hook in MIGRATION_HOOKS. In the backup image. The search's FTS5
    # tables are NOT a migration (a host without FTS5 would fail it and never start):
    # app/search.py creates them at startup.
    """
    CREATE TABLE links (
        id INTEGER PRIMARY KEY,
        kind TEXT NOT NULL CHECK (kind IN ('link', 'file')),
        value TEXT NOT NULL,
        host TEXT,
        task_id INTEGER NOT NULL REFERENCES tasks(id),
        comment_id INTEGER REFERENCES comments(id),
        author_id INTEGER NOT NULL REFERENCES users(id),
        found_at TEXT NOT NULL
    );
    CREATE INDEX idx_links_task ON links(task_id);
    CREATE INDEX idx_links_comment ON links(comment_id);
    """,
    # 18 (TT-68): the trail of the admin acts. One row per act that changed something
    # (app/admin.py: an allowlist entry added or a person it let in, created or restored;
    # an approve; a role change; a remove), written in the act's own transaction, the
    # acting admin as `actor_id`; `user_id` the person acted on (null for an entry nobody
    # holds yet); `payload` the act's details as JSON. `events` is task-keyed (and so is
    # the outbox), so a person's acts get their own table. Append-only; no foreign-key
    # action; a new table: no rebuild, the triggers of migration 13 stay. In the backup
    # image; not in `GET /api/export`.
    """
    CREATE TABLE admin_events (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        actor_id INTEGER NOT NULL REFERENCES users(id),
        type TEXT NOT NULL
            CHECK (type IN ('allowed', 'approved', 'role_changed', 'removed')),
        user_id INTEGER REFERENCES users(id),
        payload TEXT NOT NULL DEFAULT '{}',
        created_at TEXT NOT NULL
    );
    CREATE INDEX idx_admin_events_created ON admin_events(created_at);
    """,
    # 19 (TT-20a): attachments, the files of a task and of its comments (app/attachments.py).
    # The bytes live on the volume once, `DATA_DIR/files/<id>`; a row holds the name
    # (shown, never a path), the type read from the bytes, the size and the sha256.
    # `comment_id` null: a task-level file; a comment's file carries its comment's task
    # too, so one index serves the counts, the task's list and the dedupe. A delete is
    # soft (`deleted_at`: the trash, 30 days; the eviction's reason lives in its event's
    # payload), and a task's delete puts its family's rows in the trash rather than
    # removing them, so `task_id` and `comment_id` carry no foreign key (a trashed row
    # outlives its task, as a `mentions` row's `ref_id` would): the service guarantees
    # them at the insert; the uploader is a user, never deleted. AUTOINCREMENT (TT-29): a
    # file id is never handed out again. A new table: no rebuild, not in FOREIGN_KEYS_OFF,
    # no hook, the triggers of migration 13 stay. In the backup image and the export.
    """
    CREATE TABLE attachments (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        task_id INTEGER NOT NULL,
        comment_id INTEGER,
        uploader_id INTEGER NOT NULL REFERENCES users(id),
        filename TEXT NOT NULL,
        mime TEXT NOT NULL,
        size INTEGER NOT NULL CHECK (size > 0),
        sha256 TEXT NOT NULL,
        created_at TEXT NOT NULL,
        deleted_at TEXT
    );
    CREATE INDEX idx_attachments_task ON attachments(task_id, sha256);
    CREATE INDEX idx_attachments_comment ON attachments(comment_id)
        WHERE comment_id IS NOT NULL;
    CREATE INDEX idx_attachments_trash ON attachments(deleted_at)
        WHERE deleted_at IS NOT NULL;
    """,
    # 20 (TT-38a): custom statuses. One list for the whole tracker (app/statuses.py); a
    # task still stores its status by NAME (`tasks.status` keeps `Not Started`, `Working on
    # it`, `Stuck`, `Done`, and a status the team added by its one name), so no task row,
    # no event payload and no client changes; the integer id serves the admin routes. The
    # four built-ins are seeded (`dark` is Not Started's own fill, the owner's TT-40 veto
    # of the pastel grey; the rest are palette keys), `Done` the one that closes; any
    # other status a task holds (none on any DB we have) becomes an open custom
    # `cool-gray` one after them, so the triggers below never strand a row. The triggers,
    # in the subtask triggers' style (migration 8), guard behind the service's own 400:
    # a task's status must be a status's name (an insert, an update of the status), and
    # a status that tasks hold cannot be deleted. No trigger for a built-in's delete or
    # a rename: the restore deletes the seed before the image's rows, and a rename
    # updates the tasks after the status (the service enforces both). A new table: no
    # rebuild, not in FOREIGN_KEYS_OFF, no hook. In the backup image and the export.
    """
    CREATE TABLE statuses (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL UNIQUE,
        color TEXT NOT NULL,
        closes INTEGER NOT NULL DEFAULT 0 CHECK (closes IN (0, 1)),
        builtin INTEGER NOT NULL DEFAULT 0 CHECK (builtin IN (0, 1)),
        position INTEGER NOT NULL,
        created_by INTEGER REFERENCES users(id),
        created_at TEXT NOT NULL
    );
    INSERT INTO statuses (name, color, closes, builtin, position, created_at) VALUES
        ('Not Started', 'dark', 0, 1, 10, strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
        ('Working on it', 'orange', 0, 1, 20, strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
        ('Stuck', 'red', 0, 1, 30, strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
        ('Done', 'green', 1, 1, 40, strftime('%Y-%m-%dT%H:%M:%SZ', 'now'));
    INSERT INTO statuses (name, color, closes, builtin, position, created_at)
        SELECT held.status, 'cool-gray', 0, 0, 40 + 10 * ROW_NUMBER() OVER (ORDER BY held.status),
            strftime('%Y-%m-%dT%H:%M:%SZ', 'now')
        FROM (SELECT DISTINCT t.status FROM tasks t
              WHERE NOT EXISTS (SELECT 1 FROM statuses s WHERE s.name = t.status)) held;
    CREATE TRIGGER tasks_status_insert BEFORE INSERT ON tasks
    BEGIN
        SELECT RAISE(ABORT, 'bad_status: a task''s status must be the name of a status')
        WHERE NOT EXISTS (SELECT 1 FROM statuses s WHERE s.name = NEW.status);
    END;
    CREATE TRIGGER tasks_status_update BEFORE UPDATE OF status ON tasks
    BEGIN
        SELECT RAISE(ABORT, 'bad_status: a task''s status must be the name of a status')
        WHERE NOT EXISTS (SELECT 1 FROM statuses s WHERE s.name = NEW.status);
    END;
    CREATE TRIGGER statuses_in_use BEFORE DELETE ON statuses
    BEGIN
        SELECT RAISE(ABORT, 'status_in_use: tasks hold this status')
        WHERE EXISTS (SELECT 1 FROM tasks t WHERE t.status = OLD.name);
    END;
    """,
    # 21 (TT-67): Microsoft Teams, a second notification outlet. The outbox gets the
    # outlet in its key: `notification_deliveries` is rebuilt (SQLite cannot change a
    # primary key in place) with `outlet` ('telegram' / 'teams', default 'telegram') and
    # the key (event_id, user_id, outlet); every row is kept as a `telegram` one, in its
    # order (rowid), and the two indexes of migration 14 are recreated. No other table
    # points at this one, so it is a plain rebuild with the keys on (not in
    # FOREIGN_KEYS_OFF): create, copy, drop, rename, as migration 13 does; no trigger
    # names it (migration 20's `statuses` triggers are on `tasks` and `statuses`).
    # `users.notify_outlets` is where a person's notifications go ('telegram' / 'teams' /
    # 'both', default 'telegram'; `notify_mode` still decides whether they hear).
    # `teams_links` is a person's chat with our Teams bot: the conversation reference
    # Teams gives on the chat's first activity (the Entra object id, the conversation
    # id, the serviceUrl, the tenant) and `blocked_at`, stamped when Teams refuses a send
    # with 403 MessageWritesBlocked (the Telegram twin is `users.bot_blocked_at`). In
    # the backup image (`teams_links`; an older image restores every person on
    # Telegram); the outbox stays out of it.
    """
    CREATE TABLE new_notification_deliveries (
        event_id INTEGER NOT NULL REFERENCES events(id),
        user_id INTEGER NOT NULL REFERENCES users(id),
        outlet TEXT NOT NULL DEFAULT 'telegram' CHECK (outlet IN ('telegram', 'teams')),
        attempts INTEGER NOT NULL DEFAULT 0,
        last_error TEXT,
        last_attempt_at TEXT,
        next_attempt_at TEXT,
        claimed_until TEXT,
        delivered_at TEXT,
        failed_at TEXT,
        created_at TEXT NOT NULL,
        PRIMARY KEY (event_id, user_id, outlet)
    );
    INSERT INTO new_notification_deliveries (event_id, user_id, outlet, attempts, last_error,
            last_attempt_at, next_attempt_at, claimed_until, delivered_at, failed_at, created_at)
        SELECT event_id, user_id, 'telegram', attempts, last_error, last_attempt_at,
            next_attempt_at, claimed_until, delivered_at, failed_at, created_at
        FROM notification_deliveries ORDER BY rowid;
    DROP TABLE notification_deliveries;
    ALTER TABLE new_notification_deliveries RENAME TO notification_deliveries;
    CREATE INDEX idx_deliveries_pending ON notification_deliveries(next_attempt_at)
        WHERE delivered_at IS NULL AND failed_at IS NULL;
    CREATE INDEX idx_deliveries_user ON notification_deliveries(user_id);
    ALTER TABLE users ADD COLUMN notify_outlets TEXT NOT NULL DEFAULT 'telegram'
        CHECK (notify_outlets IN ('telegram', 'teams', 'both'));
    CREATE TABLE teams_links (
        user_id INTEGER PRIMARY KEY REFERENCES users(id),
        aad_object_id TEXT NOT NULL UNIQUE,
        conversation_id TEXT NOT NULL,
        service_url TEXT NOT NULL,
        tenant_id TEXT NOT NULL,
        linked_at TEXT NOT NULL,
        blocked_at TEXT
    );
    """,
    # 22 (TT-75): the fifth built-in status, `Repeating` (open, `indigo`, right after Not
    # Started: its position + 5, free because every position the app writes is a multiple
    # of 10, so the four keep theirs). A status of the team's may already hold the name in
    # any ASCII case (anyone may add one since TT-38a), and a plain insert would then hit
    # UNIQUE and fail every start: a CLOSING one steps aside first as "<name> (closing)"
    # with its tasks, an OPEN one is adopted (renamed `Repeating`, indigo, built-in, in
    # the built-in's place) with its tasks, else the row is inserted. The status row
    # before its tasks each time (`tasks_status_update` checks the new name). SQL alone:
    # no column (the link between a task and its copy lives in two `repeated` events),
    # no rebuild, not in FOREIGN_KEYS_OFF, no hook. `IMAGE_UPGRADES[21]` does the same
    # to an older image (app/backup.py).
    """
    UPDATE statuses SET name = name || ' (closing)' WHERE lower(name) = 'repeating' AND closes = 1;
    UPDATE tasks SET status = status || ' (closing)'
        WHERE lower(status) = 'repeating' AND status || ' (closing)' IN (SELECT name FROM statuses);
    UPDATE statuses SET name = 'Repeating', color = 'indigo', builtin = 1,
            position = (SELECT position FROM statuses WHERE name = 'Not Started') + 5
        WHERE lower(name) = 'repeating' AND closes = 0;
    UPDATE tasks SET status = 'Repeating'
        WHERE lower(status) = 'repeating' AND status <> 'Repeating';
    INSERT INTO statuses (name, color, closes, builtin, position, created_at)
        SELECT 'Repeating', 'indigo', 0, 1,
            (SELECT position FROM statuses WHERE name = 'Not Started') + 5,
            strftime('%Y-%m-%dT%H:%M:%SZ', 'now')
        WHERE NOT EXISTS (SELECT 1 FROM statuses WHERE name = 'Repeating');
    """,
    # 23 (TT-77): a task's dependencies, `blocked_by`: one row per (task, a task to finish
    # first), who linked it and when. Any board, either level; the pair is the key, a task
    # never waits for itself (the CHECK; the service refuses a loop, app/tasks.py
    # `parse_blocked_by`). Both ids cascade, and `delete_task` deletes the family's rows
    # both ways explicitly all the same; `blocks` (the reverse) rides the index. A new
    # table, SQL alone: no rebuild, not in FOREIGN_KEYS_OFF, no hook. In the backup image
    # and the export (`task_links`); `IMAGE_UPGRADES[22]` is the identity (an older image
    # restores with no links).
    """
    CREATE TABLE task_links (
        task_id INTEGER NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
        blocked_by_id INTEGER NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
        created_by INTEGER NOT NULL REFERENCES users(id),
        created_at TEXT NOT NULL,
        PRIMARY KEY (task_id, blocked_by_id),
        CHECK (task_id != blocked_by_id)
    );
    CREATE INDEX idx_task_links_blocker ON task_links(blocked_by_id);
    """,
    # DIGEST_MIGRATION (TT-79): `notification_deliveries.digest`, 1 on a row that waits for
    # its actor's timer and goes in one message with their other rows (app/events.py, the
    # hold), 0 on every other row and on every row written before. The outbox is not in
    # the backup image, so `IMAGE_UPGRADES[DIGEST_MIGRATION - 1]` is the identity
    # (app/backup.py).
    """
    ALTER TABLE notification_deliveries ADD COLUMN digest INTEGER NOT NULL DEFAULT 0
        CHECK (digest IN (0, 1));
    """,
    # PRIVATE_MIGRATION (TT-93): a private board, `boards.private` 1, exists only for its
    # viewers (`board_viewers`, one row per person) and the admin's session; every door
    # asks app/boards.py `visible_board_ids`. Both ids cascade. SQL alone: no rebuild, not
    # in FOREIGN_KEYS_OFF, no hook (the first private board is the startup seed's,
    # app/boards.py `seed_private_board`). In the backup image (`board_viewers`);
    # `IMAGE_UPGRADES[PRIVATE_MIGRATION - 1]` is the identity (every board public).
    """
    ALTER TABLE boards ADD COLUMN private INTEGER NOT NULL DEFAULT 0 CHECK (private IN (0, 1));
    CREATE TABLE board_viewers (
        board_id INTEGER NOT NULL REFERENCES boards(id) ON DELETE CASCADE,
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        added_by INTEGER REFERENCES users(id),
        created_at TEXT NOT NULL,
        PRIMARY KEY (board_id, user_id)
    );
    """,
    # MICROSOFT_MIGRATION (TT-102): sign in with Microsoft. `microsoft_links` is a person's
    # work account: one per person (`user_id`), one person per account (tenant, `oid`), the
    # email the sign-in last carried. `admin_events` is rebuilt (its CHECK cannot change in
    # place) to take `attached`, an admin moving a waiting Microsoft account onto a
    # teammate: create, copy in id order, drop, rename, the index again, an empty trail's
    # sequence row dropped (as a fresh table has none; a non-empty one restarts at
    # max(id), the same as before since the trail is append-only); nothing points at
    # it, so not in FOREIGN_KEYS_OFF, no hook. In the backup image (`microsoft_links`);
    # `IMAGE_UPGRADES[MICROSOFT_MIGRATION - 1]` is the identity (nobody linked).
    """
    CREATE TABLE microsoft_links (
        user_id INTEGER PRIMARY KEY REFERENCES users(id),
        tenant_id TEXT NOT NULL,
        oid TEXT NOT NULL,
        email TEXT NOT NULL,
        linked_at TEXT NOT NULL,
        UNIQUE (tenant_id, oid)
    );
    CREATE TABLE new_admin_events (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        actor_id INTEGER NOT NULL REFERENCES users(id),
        type TEXT NOT NULL
            CHECK (type IN ('allowed', 'approved', 'role_changed', 'removed', 'attached')),
        user_id INTEGER REFERENCES users(id),
        payload TEXT NOT NULL DEFAULT '{}',
        created_at TEXT NOT NULL
    );
    INSERT INTO new_admin_events (id, actor_id, type, user_id, payload, created_at)
        SELECT id, actor_id, type, user_id, payload, created_at FROM admin_events ORDER BY id;
    DROP TABLE admin_events;
    ALTER TABLE new_admin_events RENAME TO admin_events;
    CREATE INDEX idx_admin_events_created ON admin_events(created_at);
    DELETE FROM sqlite_sequence
        WHERE name = 'admin_events' AND NOT EXISTS (SELECT 1 FROM admin_events);
    """,
    # BOARDS_ADMIN_MIGRATION (TT-104): the admin arranges the boards on the page.
    # `boards.position` is their order (10, 20, 30 ... in id order, as they were listed);
    # `boards.shows_load` 1 on a board that shows the team's load, set here on `herman`,
    # the one board that showed it. A board inserted without a position (any door: the
    # API, the private board's seed, a script) goes to the bottom (the trigger). SQL alone:
    # no rebuild, not in FOREIGN_KEYS_OFF, no hook. In the backup image (the boards'
    # columns); `IMAGE_UPGRADES[BOARDS_ADMIN_MIGRATION - 1]` gives an older image's boards
    # the same two values (app/backup.py).
    """
    ALTER TABLE boards ADD COLUMN position INTEGER NOT NULL DEFAULT 0;
    ALTER TABLE boards ADD COLUMN shows_load INTEGER NOT NULL DEFAULT 0
        CHECK (shows_load IN (0, 1));
    UPDATE boards SET position = id * 10;
    UPDATE boards SET shows_load = 1 WHERE slug = 'herman';
    CREATE TRIGGER boards_at_the_bottom AFTER INSERT ON boards WHEN NEW.position = 0
    BEGIN
        UPDATE boards SET position = (SELECT max(position) FROM boards) + 10
            WHERE id = NEW.id;
    END;
    """,
    # TEAM_PAGE_MIGRATION (TT-107): the team page stored in the instance (app/team.py).
    # One row at most (`id` 1), created by the first save: an existing database gets the
    # empty table and keeps reading its TEAM_FILE. `text` null is a cleared page (the file
    # answers again); `revision` only grows. `admin_events` is rebuilt (its CHECK cannot
    # change in place) to take `team_page`, each save of the page: create, copy in id
    # order, drop, rename, the index again, an empty trail's sequence row dropped (as
    # MICROSOFT_MIGRATION does); nothing points at it, so not in FOREIGN_KEYS_OFF, no hook.
    # In the backup image (`team_page`); `IMAGE_UPGRADES[TEAM_PAGE_MIGRATION - 1]` is the
    # identity (nothing stored).
    """
    CREATE TABLE team_page (
        id INTEGER PRIMARY KEY CHECK (id = 1),
        text TEXT,
        revision INTEGER NOT NULL CHECK (revision >= 1),
        updated_by INTEGER REFERENCES users(id),
        updated_at TEXT NOT NULL
    );
    CREATE TABLE new_admin_events (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        actor_id INTEGER NOT NULL REFERENCES users(id),
        type TEXT NOT NULL CHECK (
            type IN ('allowed', 'approved', 'role_changed', 'removed', 'attached', 'team_page')
        ),
        user_id INTEGER REFERENCES users(id),
        payload TEXT NOT NULL DEFAULT '{}',
        created_at TEXT NOT NULL
    );
    INSERT INTO new_admin_events (id, actor_id, type, user_id, payload, created_at)
        SELECT id, actor_id, type, user_id, payload, created_at FROM admin_events ORDER BY id;
    DROP TABLE admin_events;
    ALTER TABLE new_admin_events RENAME TO admin_events;
    CREATE INDEX idx_admin_events_created ON admin_events(created_at);
    DELETE FROM sqlite_sequence
        WHERE name = 'admin_events' AND NOT EXISTS (SELECT 1 FROM admin_events);
    """,
    # DONE_BLUE_MIGRATION: the built-in `Done` is blue (it was green): the team reads it
    # as "closed", and keeps green for a status of its own. One row's colour, SQL alone:
    # no rebuild, not in FOREIGN_KEYS_OFF, no hook. `IMAGE_UPGRADES[DONE_BLUE_MIGRATION - 1]`
    # recolours the row of an older image the same way (app/backup.py).
    """
    UPDATE statuses SET color = 'blue' WHERE name = 'Done' AND builtin = 1;
    """,
]
# TT-79: the digest's migration is named through this constant everywhere (the image's
# upgrade, the tests), never by its number: its number is its place in MIGRATIONS.
DIGEST_MIGRATION = 24
assert "ADD COLUMN digest " in MIGRATIONS[DIGEST_MIGRATION - 1]
PRIVATE_MIGRATION = 25  # TT-93, named the same way
assert "board_viewers" in MIGRATIONS[PRIVATE_MIGRATION - 1]
MICROSOFT_MIGRATION = 26  # TT-102, named the same way
assert "microsoft_links" in MIGRATIONS[MICROSOFT_MIGRATION - 1]
BOARDS_ADMIN_MIGRATION = 27  # TT-104, named the same way
assert "shows_load" in MIGRATIONS[BOARDS_ADMIN_MIGRATION - 1]
TEAM_PAGE_MIGRATION = 28  # TT-107, named the same way
assert "team_page" in MIGRATIONS[TEAM_PAGE_MIGRATION - 1]
DONE_BLUE_MIGRATION = 29  # the built-in Done's colour, named the same way
assert "color = 'blue'" in MIGRATIONS[DONE_BLUE_MIGRATION - 1]


def _backfill_mentions(conn: sqlite3.Connection) -> None:
    """Migration 16's data step: the mention rows of every text already written."""
    from app.mentions import backfill_mentions  # late: app.mentions -> app.events -> app.db

    stored = backfill_mentions(conn)
    log.info("migration 16: %d mention(s) of existing texts stored", stored)


def _backfill_links(conn: sqlite3.Connection) -> None:
    """Migration 17's data step: the link rows of every text already written."""
    from app.links import backfill_links  # late, as migration 16's

    stored = backfill_links(conn)
    kinds: dict[str, int] = {"link": 0, "file": 0}
    for kind, count in conn.execute("SELECT kind, COUNT(*) FROM links GROUP BY kind"):
        kinds[str(kind)] = int(count)
    log.info(
        "migration 17: %d row(s) of existing texts stored: %d link(s), %d file name(s)",
        stored,
        kinds["link"],
        kinds["file"],
    )


# Python steps of a migration, run right after its SQL inside the same transaction (a
# data step SQL cannot express). Append-only like MIGRATIONS: the step of a released
# migration never changes.
MIGRATION_HOOKS: dict[int, Callable[[sqlite3.Connection], None]] = {
    16: _backfill_mentions,
    17: _backfill_links,
}

# Migrations that rebuild a table other tables point at (create, copy, drop,
# rename) run with foreign keys OFF, as the SQLite ALTER TABLE procedure says:
# with them ON, `DROP TABLE tasks` first deletes every row through the
# children's foreign keys and fails. The pragma is a no-op inside a
# transaction, so `migrate()` switches it off before its `BEGIN IMMEDIATE`
# when one of these is pending, back on after, and runs
# `PRAGMA foreign_key_check` itself after each migration of that batch.
# The WHOLE pending batch runs with the keys off, not only the listed
# migration: a DB several versions behind applies every later migration of
# the same deploy without foreign-key actions, so no migration may rely on
# ON DELETE CASCADE / SET NULL (delete the children explicitly).
FOREIGN_KEYS_OFF: frozenset[int] = frozenset({13})


def schema_version(conn: sqlite3.Connection) -> int:
    """The applied schema version; 0 for a DB that was never migrated. Read-only."""
    exists = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'schema_version'"
    ).fetchone()
    if not exists:
        return 0
    row = conn.execute("SELECT MAX(version) FROM schema_version").fetchone()
    return int(row[0]) if row and row[0] is not None else 0


def _statements(script: str) -> list[str]:
    """Split a migration script into complete SQL statements."""
    statements: list[str] = []
    buffer = ""
    for line in script.splitlines(keepends=True):
        buffer += line
        if sqlite3.complete_statement(buffer):
            if buffer.strip():
                statements.append(buffer.strip())
            buffer = ""
    if buffer.strip():
        raise ValueError(f"incomplete SQL statement in migration: {buffer.strip()[:60]!r}")
    return statements


# TT-103: the migration after whose script the instance's boards are inserted, and the
# boards `migrate` seeds when its caller names none (none: the app passes SEED_BOARDS).
BOARDS_MIGRATION = 5
SEED_BOARDS: tuple[tuple[str, str], ...] = ()


def _seed_boards(conn: sqlite3.Connection, boards: Sequence[tuple[str, str]]) -> None:
    """Migration 5's boards, (slug, name) in their order; a slug that exists is kept."""
    now = now_iso()
    for slug, name in boards:
        conn.execute(
            "INSERT OR IGNORE INTO boards (slug, name, created_at) VALUES (?, ?, ?)",
            (slug, name, now),
        )


def migrate(conn: sqlite3.Connection, boards: Sequence[tuple[str, str]] | None = None) -> int:
    """Apply every migration newer than the recorded version; return the version.
    `boards` (slug, name) are what migration 5 seeds on a fresh database (None:
    `SEED_BOARDS`); a database past 5 ignores them.

    The version is re-read under `BEGIN IMMEDIATE`, so two processes starting on
    an empty DATA_DIR at the same moment (server + scripts/admin.py) serialize:
    the second one waits for the write lock, sees the new version, does nothing.

    When a pending migration is in `FOREIGN_KEYS_OFF`, the connection's foreign
    keys are switched off before the transaction (the pragma cannot change
    inside one) and back on after, success or not. The whole batch then runs
    without them, so every migration of it is followed by
    `PRAGMA foreign_key_check`: a reference it broke rolls everything back.
    A violation that was already there before the batch is left as it was and
    logged (a rebuild copies rows, it does not repair them).
    """
    conn.execute(
        "CREATE TABLE IF NOT EXISTS schema_version ("
        "version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)"
    )
    if conn.in_transaction:
        conn.commit()
    unlocked = schema_version(conn)
    if unlocked >= len(MIGRATIONS):
        return len(MIGRATIONS)
    # Read before the lock: once it is held the pending set can only be smaller
    # (another process got there first), so this never leaves the keys on for
    # a migration that needs them off.
    pending = range(unlocked + 1, len(MIGRATIONS) + 1)
    keys_off = any(version in FOREIGN_KEYS_OFF for version in pending)
    switched = keys_off and _foreign_keys_on(conn)
    if switched:
        conn.execute("PRAGMA foreign_keys=OFF")
        if _foreign_keys_on(conn):
            raise RuntimeError("migrate: foreign keys could not be switched off")
    try:
        _apply_migrations(
            conn, check_keys=keys_off, boards=SEED_BOARDS if boards is None else boards
        )
    finally:
        if switched:
            conn.execute("PRAGMA foreign_keys=ON")
    return len(MIGRATIONS)


def _foreign_keys_on(conn: sqlite3.Connection) -> bool:
    return bool(conn.execute("PRAGMA foreign_keys").fetchone()[0])


def _foreign_key_violations(conn: sqlite3.Connection) -> set[tuple[object, ...]]:
    """`PRAGMA foreign_key_check` rows: (table, rowid, parent table, key index)."""
    return {tuple(row) for row in conn.execute("PRAGMA foreign_key_check")}


def _apply_migrations(
    conn: sqlite3.Connection, *, check_keys: bool, boards: Sequence[tuple[str, str]]
) -> None:
    """The pending migrations in one `BEGIN IMMEDIATE` transaction (see `migrate`)."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        current = schema_version(conn)
        pending = range(current + 1, len(MIGRATIONS) + 1)
        known = _foreign_key_violations(conn) if check_keys and pending else set()
        if known:
            log.warning(
                "%d foreign key violation(s) predate this migration; left as they are",
                len(known),
            )
        for version in pending:
            for statement in _statements(MIGRATIONS[version - 1]):
                conn.execute(statement)
            if version == BOARDS_MIGRATION:
                _seed_boards(conn, boards)
            hook = MIGRATION_HOOKS.get(version)
            if hook is not None:
                hook(conn)
            if check_keys:
                broken = _foreign_key_violations(conn) - known
                if broken:
                    sample = ", ".join(str(row) for row in sorted(broken, key=str)[:3])
                    raise sqlite3.IntegrityError(
                        f"migration {version} broke {len(broken)} foreign key "
                        f"reference(s): {sample}"
                    )
            conn.execute(
                "INSERT INTO schema_version (version, applied_at) VALUES (?, ?)",
                (version, now_iso()),
            )
            log.info("applied migration %d", version)
        conn.commit()
    except Exception:
        conn.rollback()
        log.exception("migration failed; rolled back")
        raise


def seed(conn: sqlite3.Connection, settings: Settings) -> None:
    """Idempotent seed from the environment: the allowlist, env admins by id.

    Boards are not seeded here: migration 5 seeds SEED_BOARDS, once; the configured
    private board is created here once its owner exists (app/boards.py
    `seed_private_board`).
    ADMIN_USERNAMES are not applied here: a stored username may be stale.
    The bot applies them on a person's first contact (app/bot/access.py).
    """
    now = now_iso()
    entries = [("phone", phone, "ALLOWED_PHONES") for phone in settings.allowed_phones]
    entries += [("username", name, "ALLOWED_USERNAMES") for name in settings.allowed_usernames]
    with conn:
        for kind, value, note in entries:
            conn.execute(
                "INSERT OR IGNORE INTO allowlist (kind, value, note, added_by, created_at) "
                "VALUES (?, ?, ?, NULL, ?)",
                (kind, value, note, now),
            )
        for telegram_id in settings.admin_telegram_ids:
            conn.execute(
                "UPDATE users SET role = 'admin' WHERE telegram_id = ? AND role != 'admin'",
                (telegram_id,),
            )
    if settings.private_board is not None:
        from app.boards import seed_private_board  # late: app.boards -> app.db

        seed_private_board(conn, settings.private_board)


def open_migrated(settings: Settings) -> sqlite3.Connection:
    """The instance's database, the data dir created and every migration applied with the
    instance's `SEED_BOARDS`: whoever opens a fresh DATA_DIR first (the server, a script)
    seeds the boards, never an empty migration 5. The one door for every caller that may
    create the database (a restore writes its own new file)."""
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    conn = connect(settings.db_path)
    try:
        migrate(conn, settings.seed_boards)
    except BaseException:
        conn.close()
        raise
    return conn


def init_db(settings: Settings) -> None:
    """Migrate (`open_migrated`) and seed. Called by the app lifespan and scripts."""
    conn = open_migrated(settings)
    try:
        seed(conn, settings)
    finally:
        conn.close()
