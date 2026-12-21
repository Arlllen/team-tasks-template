"""Who is writing to the bot, and letting people in.

Three ways in, checked in this order:

1. Env admins: a Telegram id in `ADMIN_TELEGRAM_IDS` (always) or a username
   in `ADMIN_USERNAMES` (first contact only: once the account is known, its
   stored role decides) becomes an `active` admin, no phone.
2. An allowlisted username (`ALLOWED_USERNAMES`, `/allow @name`): `active` on
   first contact, no phone. Re-checked for `pending` users on every message,
   so adding a name later lets them in with their next command.
3. The phone: the contact the user shares must be their own; an allowlisted
   phone means `active`, anything else `pending` until an admin approves.

`disabled` users are never re-activated here (env admins excepted: the
environment is the owner's word). TT-68: a username held by a removed teammate
who never opened the bot (a `disabled` row with no Telegram account) lets
nobody in by itself, even when `ALLOWED_USERNAMES` put the entry back at a
deploy: the sender goes the phone way (a new `pending` row, the admins are
told); `tasks allow @name` makes that row `pending` again, and then the
username binds it as before.

Every message and button also refreshes the person's language fields
(TT-24, app/bot/language.py): `telegram_lang` from Telegram's
`language_code`, and a language chosen before the users row existed moves
onto the row.
"""

from __future__ import annotations

import logging
import sqlite3
from dataclasses import dataclass
from typing import Any

from app.allowlist import is_allowed
from app.avatars import forget_avatar
from app.bot.language import pending_choice
from app.config import Settings, normalize_username
from app.db import now_iso
from app.users import User, get_user, get_user_by_phone, get_user_by_telegram_id

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Sender:
    """`message.from` / `callback_query.from` of a Telegram update."""

    telegram_id: int
    first_name: str
    last_name: str | None = None
    username: str | None = None  # as Telegram reports it, case kept
    language_code: str | None = None  # the language of the person's Telegram app

    @property
    def name(self) -> str:
        full = " ".join(part for part in (self.first_name, self.last_name) if part).strip()
        if full:
            return full
        return f"@{self.username}" if self.username else f"Telegram user {self.telegram_id}"

    @property
    def username_key(self) -> str | None:
        """The username as the allowlist stores it (lower-case, no `@`)."""
        return normalize_username(self.username) if self.username else None

    @classmethod
    def from_update(cls, data: object) -> Sender | None:
        if not isinstance(data, dict) or data.get("is_bot"):
            return None
        raw_id = data.get("id")
        if not isinstance(raw_id, int) or isinstance(raw_id, bool):
            return None
        return cls(
            telegram_id=raw_id,
            first_name=_text(data.get("first_name")),
            last_name=_text(data.get("last_name")) or None,
            username=_text(data.get("username")) or None,
            language_code=_text(data.get("language_code"))[:16] or None,
        )


def _text(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def is_env_admin(settings: Settings, sender: Sender, *, first_contact: bool = True) -> bool:
    """ADMIN_TELEGRAM_IDS always count; ADMIN_USERNAMES only on first contact.

    A username can change hands, so it bootstraps an account once; after
    that the stored role decides.
    """
    if sender.telegram_id in settings.admin_telegram_ids:
        return True
    key = sender.username_key
    return first_contact and key is not None and key in settings.admin_usernames


def find_user_by_username(conn: sqlite3.Connection, username: str) -> User | None:
    """Case-insensitive; a row bound to a Telegram account wins over an unbound one."""
    row = conn.execute(
        "SELECT * FROM users WHERE lower(username) = ? ORDER BY telegram_id IS NULL, id LIMIT 1",
        (username.lower(),),
    ).fetchone()
    return User.from_row(row) if row else None


def held_by_removed(conn: sqlite3.Connection, key: str) -> bool:
    """TT-68: whether a removed teammate who never opened the bot holds this username
    (lower-case, no `@`): a `disabled` row with no Telegram account. Such a username
    lets nobody in by itself: `seed()` may have put its entry back (the env list), and
    `_bind_or_create` would skip the disabled row and let the sender in as a new one."""
    row = conn.execute(
        "SELECT 1 FROM users WHERE lower(username) = ? AND state = 'disabled' "
        "AND telegram_id IS NULL LIMIT 1",
        (key,),
    ).fetchone()
    return row is not None


def admit(conn: sqlite3.Connection, settings: Settings, sender: Sender) -> User | None:
    """The sender's user row after applying ways 1 and 2 above; None if unknown.

    For a known account the stored username is refreshed from what Telegram
    reports now (a removed username is cleared), so an old `@username` stops
    pointing at someone who renamed. The stored name is kept once it is set
    (TT-06 review S6): the import writes full names to distinguish namesakes.
    Only an empty name takes Telegram's.
    """
    key = sender.username_key
    username_allowed = (
        key is not None and is_allowed(conn, username=key) and not held_by_removed(conn, key)
    )
    user = get_user_by_telegram_id(conn, sender.telegram_id)
    if user is None:
        env_admin = is_env_admin(settings, sender, first_contact=True)
        if not (env_admin or username_allowed):
            return None
        created = _bind_or_create(conn, sender, admin=env_admin)
        return refresh_language(conn, created, sender) if created is not None else None

    env_admin = is_env_admin(settings, sender, first_contact=False)
    changes: dict[str, str | None] = {}
    if sender.username != user.username:
        changes["username"] = sender.username
    if not user.name.strip() and sender.name != user.name:
        changes["name"] = sender.name
    if env_admin:
        if user.role != "admin":
            changes["role"] = "admin"
        if user.state != "active":
            changes["state"] = "active"
    elif user.state == "pending" and (username_allowed or is_allowed(conn, phone=user.phone)):
        changes["state"] = "active"
    if changes:
        assignments = ", ".join(f"{column} = ?" for column in changes)  # fixed column names
        with conn:
            conn.execute(
                f"UPDATE users SET {assignments} WHERE id = ?", [*changes.values(), user.id]
            )
        if "state" in changes:
            log.info("user #%d let in (%s)", user.id, "env admin" if env_admin else "allowlist")
        user = get_user(conn, user.id)
    return refresh_language(conn, user, sender) if user is not None else None


def refresh_language(conn: sqlite3.Connection, user: User, sender: Sender) -> User:
    """Keep the row's language fields current (TT-24).

    `telegram_lang` becomes the `language_code` of this update (an update
    without one leaves it as it was); a language the person chose before the
    row existed (`bot_language.lang`) becomes `users.lang` when none is set.
    """
    changes: dict[str, str] = {}
    if sender.language_code and sender.language_code != user.telegram_lang:
        changes["telegram_lang"] = sender.language_code
    if user.lang is None:
        chosen = pending_choice(conn, sender.telegram_id)
        if chosen is not None:
            changes["lang"] = chosen
    if not changes:
        return user
    assignments = ", ".join(f"{column} = ?" for column in changes)  # fixed column names
    with conn:
        conn.execute(f"UPDATE users SET {assignments} WHERE id = ?", [*changes.values(), user.id])
    return get_user(conn, user.id) or user


def _bind_or_create(conn: sqlite3.Connection, sender: Sender, *, admin: bool) -> User | None:
    """Bind an unbound row with the same username (e.g. made by an import), else insert."""
    key = sender.username_key
    row = None
    if key is not None:
        row = conn.execute(
            "SELECT * FROM users WHERE lower(username) = ? AND telegram_id IS NULL "
            "ORDER BY id LIMIT 1",
            (key,),
        ).fetchone()
    try:
        with conn:
            if row is not None and (admin or row["state"] != "disabled"):
                conn.execute(
                    "UPDATE users SET telegram_id = ?, username = ?, state = 'active', "
                    "role = CASE WHEN ? THEN 'admin' ELSE role END WHERE id = ?",
                    (sender.telegram_id, sender.username, admin, row["id"]),
                )
                log.info("user #%d bound to a Telegram account by username", row["id"])
            else:
                conn.execute(
                    "INSERT INTO users (telegram_id, name, username, role, state, created_at) "
                    "VALUES (?, ?, ?, ?, 'active', ?)",
                    (
                        sender.telegram_id,
                        sender.name,
                        sender.username,
                        "admin" if admin else "member",
                        now_iso(),
                    ),
                )
                log.info(
                    "new %s let in by %s",
                    "admin" if admin else "user",
                    "env" if admin else "username",
                )
    except sqlite3.IntegrityError:
        log.warning("user row for a Telegram account appeared concurrently; re-reading it")
    return get_user_by_telegram_id(conn, sender.telegram_id)


def _unbound_by_username(conn: sqlite3.Connection, sender: Sender) -> User | None:
    """A row the Monday import made for this @username (no Telegram, no phone yet).

    The phone path binds it like `_bind_or_create` does for an allowlisted
    username, so a person whose username is not on the allowlist still ends up
    on their imported tasks instead of in a second row (TT-06).
    """
    key = sender.username_key
    if key is None:
        return None
    row = conn.execute(
        "SELECT * FROM users WHERE lower(username) = ? AND telegram_id IS NULL "
        "AND phone IS NULL AND state != 'disabled' ORDER BY id LIMIT 1",
        (key,),
    ).fetchone()
    return User.from_row(row) if row else None


@dataclass(frozen=True)
class ContactResult:
    """`outcome`: active | pending | disabled | conflict."""

    outcome: str
    user: User | None = None
    newly_pending: bool = False


def register_contact(
    conn: sqlite3.Connection, settings: Settings, sender: Sender, phone: str
) -> ContactResult:
    """Upsert the sender with their own (already verified) phone and decide the state."""
    by_telegram = get_user_by_telegram_id(conn, sender.telegram_id)
    by_phone = get_user_by_phone(conn, phone)
    if by_phone is not None and by_phone.telegram_id not in (None, sender.telegram_id):
        log.warning("phone of user #%d shared by another Telegram account", by_phone.id)
        return ContactResult("conflict")
    if by_telegram is not None and by_phone is not None and by_telegram.id != by_phone.id:
        log.warning("phone of user #%d shared by user #%d", by_phone.id, by_telegram.id)
        return ContactResult("conflict")

    env_admin = is_env_admin(settings, sender, first_contact=by_telegram is None)
    target = by_telegram or by_phone or _unbound_by_username(conn, sender)
    if target is not None and target.state == "disabled" and not env_admin:
        return ContactResult("disabled", target)
    key = sender.username_key
    if key is not None and held_by_removed(conn, key):
        key = None  # TT-68: a removed teammate's username lets nobody in (see `admit`)
    allowed = env_admin or is_allowed(conn, phone=phone, username=key)
    state = "active" if allowed or (target is not None and target.is_active) else "pending"
    already_waiting = target is not None and target.state == "pending" and target.phone == phone
    try:
        with conn:
            if target is not None:
                conn.execute(
                    "UPDATE users SET telegram_id = ?, phone = ?, name = ?, username = ?, "
                    "state = ?, role = CASE WHEN ? THEN 'admin' ELSE role END WHERE id = ?",
                    (
                        sender.telegram_id,
                        phone,
                        target.name if target.name.strip() else sender.name,  # kept once set
                        sender.username or target.username,
                        state,
                        env_admin,
                        target.id,
                    ),
                )
            else:
                conn.execute(
                    "INSERT INTO users (telegram_id, phone, name, username, role, state, "
                    "created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (
                        sender.telegram_id,
                        phone,
                        sender.name,
                        sender.username,
                        "admin" if env_admin else "member",
                        state,
                        now_iso(),
                    ),
                )
    except sqlite3.IntegrityError:
        log.warning("contact from a Telegram account conflicts with an existing user")
        return ContactResult("conflict")
    user = get_user_by_telegram_id(conn, sender.telegram_id)
    if user is not None:
        user = refresh_language(conn, user, sender)  # a row just made takes the chosen language
    return ContactResult(state, user, newly_pending=state == "pending" and not already_waiting)


def admins(conn: sqlite3.Connection) -> list[User]:
    rows = conn.execute("SELECT * FROM users WHERE role = 'admin' ORDER BY id").fetchall()
    return [User.from_row(row) for row in rows]


def admin_names(conn: sqlite3.Connection, settings: Settings) -> str:
    """Who lets a waiting person in (TT-100, `{admins}`): the active admins' names as the
    team sees them; with none yet, the ADMIN_USERNAMES handles; "-" with neither."""
    names = [user.name for user in admins(conn) if user.is_active]
    if not names:
        names = [f"@{name}" for name in settings.admin_usernames]
    return ", ".join(names) or "-"


def set_state(conn: sqlite3.Connection, settings: Settings, user_id: int, state: str) -> None:
    """Change a person's state. Leaving `active` (pending, disabled) also takes their
    Telegram photo off (TT-14): the flag and the stored file go, since nobody checks
    it for them any more (the bot fetches photos of active people only)."""
    with conn:
        conn.execute("UPDATE users SET state = ? WHERE id = ?", (state, user_id))
    if state != "active":
        forget_avatar(conn, settings, user_id)


def set_notify_mode(conn: sqlite3.Connection, user_id: int, mode: str) -> None:
    with conn:
        conn.execute("UPDATE users SET notify_mode = ? WHERE id = ?", (mode, user_id))
