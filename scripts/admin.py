"""Local admin CLI on the DB for dev without the Telegram bot.

    python scripts/admin.py create-user --name NAME [--username U] [--phone P] [--role admin|member]
                                        [--pending]
    python scripts/admin.py list-users
    python scripts/admin.py login-link --user ID
    python scripts/admin.py api-token --user ID --label L
    python scripts/admin.py allow-phone --phone P [--note N]
    python scripts/admin.py allow-username --username U [--note N]
    python scripts/admin.py set-role --user ID --role admin|member
    python scripts/admin.py restore --image PATH [--to FILE]   (a new DB file only)

It reads the same settings as the server (`.env` in the repo root, then the
environment), migrates and seeds the DB first, and acts on `DATA_DIR/tasks.db`
directly. Every command is a plain function too, so tests call them directly.
`import --plan FILE [--dry-run]` exists only where `app/importer.py` does (`import_plan`).
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import sqlite3
import sys
from pathlib import Path
from types import TracebackType
from typing import Any, Literal

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:  # `python scripts/admin.py` puts scripts/ first, not the root
    sys.path.insert(0, str(ROOT))

from app.allowlist import add_entry  # noqa: E402
from app.auth import create_api_token, create_login_link, login_url  # noqa: E402
from app.backup import restore_image, write_manual_backup  # noqa: E402
from app.config import (  # noqa: E402
    Settings,
    load_settings,
    normalize_phone,
    normalize_username,
)
from app.db import MAX_ROW_ID, connect, migrate, now_iso, open_migrated, seed  # noqa: E402
from app.errors import ApiError  # noqa: E402
from app.users import ROLES, User, get_user  # noqa: E402


class AdminError(Exception):
    """A user-facing failure of an admin command (exit code 1)."""


def _require_user(conn: sqlite3.Connection, user_id: int) -> User:
    if not 0 < user_id <= MAX_ROW_ID:
        raise AdminError(f"no user with id {user_id}")
    user = get_user(conn, user_id)
    if user is None:
        raise AdminError(f"no user with id {user_id}")
    return user


def _phone(raw: str) -> str:
    phone = normalize_phone(raw)
    if phone is None:
        raise AdminError(f"{raw!r} is not an E.164 phone number (e.g. +380501234567)")
    return phone


def _role(raw: str) -> str:
    if raw not in ROLES:
        raise AdminError(f"role must be one of: {', '.join(ROLES)}")
    return raw


def create_user(
    conn: sqlite3.Connection,
    name: str,
    username: str | None = None,
    phone: str | None = None,
    role: str = "member",
    *,
    pending: bool = False,
) -> int:
    """Create an `active` user; returns the new id. `pending` (TT-60): a teammate who
    has not opened the bot yet, like a row the Monday import makes (with the username
    on the allowlist, `allow-username`, a task can go to them)."""
    clean_name = name.strip()
    if not clean_name:
        raise AdminError("name is required")
    clean_username = (username or "").strip().lstrip("@") or None
    clean_phone = _phone(phone) if phone else None
    try:
        with conn:
            cur = conn.execute(
                "INSERT INTO users (name, username, phone, role, state, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (
                    clean_name,
                    clean_username,
                    clean_phone,
                    _role(role),
                    "pending" if pending else "active",
                    now_iso(),
                ),
            )
    except sqlite3.IntegrityError as exc:
        raise AdminError(f"cannot create user: {exc}") from exc
    user_id = cur.lastrowid
    assert user_id is not None
    return user_id


def list_users(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    """Every user with the private fields (this is a local admin tool)."""
    rows = conn.execute(
        "SELECT id, name, username, phone, telegram_id, role, state, created_at "
        "FROM users ORDER BY id"
    ).fetchall()
    return [dict(row) for row in rows]


def login_link(conn: sqlite3.Connection, settings: Settings, user_id: int) -> str:
    """A login URL, any device (valid LOGIN_LINK_TTL_MIN minutes) built from PUBLIC_URL."""
    user = _require_user(conn, user_id)
    if not user.is_active:
        raise AdminError(f"user {user_id} is {user.state}; only active users can log in")
    return login_url(settings, create_login_link(conn, user.id))


def api_token(conn: sqlite3.Connection, user_id: int, label: str) -> str:
    """A new bearer token for the user; only its hash is stored."""
    user = _require_user(conn, user_id)
    if not label.strip():
        raise AdminError("label is required")
    return create_api_token(conn, user.id, label.strip())


def allow_phone(conn: sqlite3.Connection, phone: str, note: str | None = None) -> str:
    """Add a phone to the allowlist (idempotent); returns the normalized phone."""
    clean = _phone(phone)
    add_entry(conn, "phone", clean, note=note or "scripts/admin.py")
    return clean


def allow_username(conn: sqlite3.Connection, username: str, note: str | None = None) -> str:
    """Add a Telegram username to the allowlist (idempotent); returns it normalized."""
    clean = normalize_username(username)
    if clean is None:
        raise AdminError(f"{username!r} is not a Telegram username (e.g. @ann_example)")
    add_entry(conn, "username", clean, note=note or "scripts/admin.py")
    return clean


def set_role(conn: sqlite3.Connection, user_id: int, role: str) -> None:
    _require_user(conn, user_id)
    with conn:
        conn.execute("UPDATE users SET role = ? WHERE id = ?", (_role(role), user_id))


def restore(settings: Settings, image_path: Path, to: Path | None = None) -> dict[str, int]:
    """Build a NEW database file from a backup image (nightly or manual).

    The file is `to`, else `DATA_DIR/tasks.db`; it must not exist (nor its
    `-wal` / `-shm`), so a restore never mixes two states. On a live service
    restore to a sibling file (`--to /data/undo.db`) and swap it in with one
    `mv` (docs/OPERATIONS.md, Monday import, undo): moving the live DB away
    first would let the next request create an empty one. Migrates the new
    file, loads the image (older images are upgraded, app/backup.py), then
    leaves it as one self-contained file (journal mode DELETE; the app turns
    WAL back on when it opens it). No seed: the server's startup fills the
    allowlist from the environment. Returns the rows per table.
    """
    target = (to or settings.db_path).resolve()
    for path in (target, Path(f"{target}-wal"), Path(f"{target}-shm")):
        if path.exists():
            raise AdminError(f"{path} exists: restore writes a new file only")
    try:
        image = json.loads(image_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise AdminError(f"cannot read the image {image_path}: {exc}") from exc
    target.parent.mkdir(parents=True, exist_ok=True)
    conn = connect(target)
    try:
        migrate(conn)
        counts = restore_image(conn, image, settings.files_dir)
        conn.execute("PRAGMA journal_mode=DELETE")
        return counts
    except ValueError as exc:
        raise AdminError(f"restore refused: {exc}") from exc
    finally:
        conn.close()


class _RollBack(sqlite3.Connection):
    """A dry run's connection: `with conn:` rolls back instead of committing."""

    def __exit__(
        self,
        type: type[BaseException] | None,
        value: BaseException | None,
        traceback: TracebackType | None,
        /,
    ) -> Literal[False]:
        self.rollback()
        return False


def has_importer() -> bool:
    """Whether `app/importer.py` is here: the clean export (scripts/export_template.py)
    leaves it out, and then `import` is not a command."""
    return importlib.util.find_spec("app.importer") is not None


def import_plan(settings: Settings, plan_path: Path, *, dry_run: bool = False) -> dict[str, Any]:
    """The Monday import (TT-06) as a repo-side act (TT-68): the plan file that
    scripts/monday_import.py `--plan FILE` wrote, applied to DATA_DIR/tasks.db through
    app/importer.py `apply_plan` in ONE transaction, silently (nobody is notified; the
    same rules as ever: idempotent through `monday_map`, redacted again). Without
    `dry_run` a manual backup image is written first (`backup` names it); `dry_run`
    applies the plan inside a transaction it rolls back, writes nothing (no seed, no
    backup) and answers the same counts. A bad plan is an AdminError naming the Monday
    item, and the DB is as it was. Returns apply_plan's answer plus `backup`, `dry_run`.

    The only way to run the Monday import: it has no HTTP door (owner, 2026-09-25: "one
    must touch the development repo, not just run a command"). It runs where the repo
    is: locally, or on production over `railway ssh` with the plan copied to /data/ first
    (docs/OPERATIONS.md, Monday import; never re-run on production after the first).
    """
    from app.importer import apply_plan  # the clean export has no importer (has_importer)

    try:
        plan = json.loads(plan_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise AdminError(f"cannot read the plan {plan_path}: {exc}") from exc
    open_migrated(settings).close()  # the schema only: a current DB is left as it is
    backup = None if dry_run else write_manual_backup(settings).name
    conn = connect(settings.db_path, factory=_RollBack if dry_run else sqlite3.Connection)
    try:
        result = apply_plan(conn, plan)
    except ApiError as exc:
        raise AdminError(f"plan refused, nothing of it was written: {exc.message}") from exc
    finally:
        conn.close()
    return {**result, "backup": backup, "dry_run": dry_run}


def import_text(result: dict[str, Any]) -> str:
    """What `import` prints (ASCII: an ssh session's terminal may not be UTF-8)."""
    counts = ", ".join(f"{key} {value}" for key, value in result["counts"].items())
    totals = ", ".join(f"{key} {value}" for key, value in result["totals"].items())
    if result["dry_run"]:
        return f"dry run, nothing written: {counts}\nthe DB would hold from Monday: {totals}"
    return (
        f"backup written: {result['backup']}\nimported: {counts}\n"
        f"the DB holds from Monday: {totals}"
    )


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="scripts/admin.py", description="Team Tasks local admin (acts on DATA_DIR/tasks.db)"
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("create-user", help="create an active user (--pending: not in the bot yet)")
    p.add_argument("--name", required=True)
    p.add_argument("--username")
    p.add_argument("--phone")
    p.add_argument("--role", default="member", choices=ROLES)
    p.add_argument(
        "--pending",
        action="store_true",
        help="a teammate who has not opened the bot yet (state pending, as the import makes)",
    )

    sub.add_parser("list-users", help="list every user")

    p = sub.add_parser("login-link", help="print a login URL (works for an hour)")
    p.add_argument("--user", type=int, required=True)

    p = sub.add_parser("api-token", help="print a new api token (shown once)")
    p.add_argument("--user", type=int, required=True)
    p.add_argument("--label", required=True)

    p = sub.add_parser("allow-phone", help="add a phone to the allowlist")
    p.add_argument("--phone", required=True)
    p.add_argument("--note")

    p = sub.add_parser("allow-username", help="add a Telegram username to the allowlist")
    p.add_argument("--username", required=True)
    p.add_argument("--note")

    p = sub.add_parser("set-role", help="change a user's role")
    p.add_argument("--user", type=int, required=True)
    p.add_argument("--role", required=True, choices=ROLES)

    p = sub.add_parser("restore", help="rebuild DATA_DIR/tasks.db from a backup image")
    p.add_argument("--image", type=Path, required=True)
    p.add_argument("--to", type=Path, help="the new DB file (default DATA_DIR/tasks.db)")

    if has_importer():
        p = sub.add_parser(
            "import", help="apply a Monday import plan to DATA_DIR/tasks.db (backup first)"
        )
        p.add_argument("--plan", type=Path, required=True, help="the plan (monday_import.py)")
        p.add_argument("--dry-run", action="store_true", help="count only, write nothing")
    return parser


def main(argv: list[str] | None = None, settings: Settings | None = None) -> int:
    args = _parser().parse_args(argv)
    resolved = settings if settings is not None else load_settings()
    if args.command == "restore":  # before anything opens (and so creates) the DB
        try:
            counts = restore(resolved, args.image, args.to)
        except AdminError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1
        print("restored: " + ", ".join(f"{table} {n}" for table, n in counts.items()))
        return 0
    if args.command == "import":  # no seed: a dry run writes nothing
        try:
            result = import_plan(resolved, args.plan, dry_run=args.dry_run)
        except AdminError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1
        print(import_text(result))
        return 0
    conn = open_migrated(resolved)  # a fresh DATA_DIR gets SEED_BOARDS here, not an empty seed
    try:
        seed(conn, resolved)
        command: str = args.command
        if command == "create-user":
            user_id = create_user(
                conn, args.name, args.username, args.phone, args.role, pending=args.pending
            )
            print(f"created user {user_id}")
        elif command == "list-users":
            for row in list_users(conn):
                print(
                    f"{row['id']}\t{row['name']}\t@{row['username'] or '-'}\t"
                    f"{row['phone'] or '-'}\ttg={row['telegram_id'] or '-'}\t"
                    f"{row['role']}\t{row['state']}"
                )
        elif command == "login-link":
            print(login_link(conn, resolved, args.user))
        elif command == "api-token":
            print(api_token(conn, args.user, args.label))
        elif command == "allow-phone":
            print(f"allowed {allow_phone(conn, args.phone, args.note)}")
        elif command == "allow-username":
            print(f"allowed @{allow_username(conn, args.username, args.note)}")
        elif command == "set-role":
            set_role(conn, args.user, args.role)
            print(f"user {args.user} is now {args.role}")
    except AdminError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    finally:
        conn.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
