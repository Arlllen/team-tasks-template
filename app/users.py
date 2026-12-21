"""The user record and its public projections.

`User` carries private fields (phone, telegram_id) for server-side use only;
everything that leaves the process goes through `public()` / `ref()`.
"""

from __future__ import annotations

import sqlite3
import unicodedata
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

ROLES: tuple[str, ...] = ("admin", "member")
STATES: tuple[str, ...] = ("pending", "active", "disabled")
# Which bot notifications a user gets (docs/ARCHITECTURE.md, Notification rules):
# mine = only tasks assigned to them, all = every task on the board, off = nothing.
NOTIFY_MODES: tuple[str, ...] = ("mine", "all", "off")
DEFAULT_NOTIFY_MODE = "mine"
# TT-67 (migration 21): where they go, once the mode says a person hears: the Telegram
# bot, Microsoft Teams, or both (app/events.py `delivery_outlets`: Teams only when it is
# reachable for the person, else Telegram; a switch never mutes anyone).
NOTIFY_OUTLETS: tuple[str, ...] = ("telegram", "teams", "both")
DEFAULT_NOTIFY_OUTLETS = "telegram"


@dataclass(frozen=True)
class User:
    id: int
    name: str
    username: str | None
    role: str
    state: str
    telegram_id: int | None
    phone: str | None
    created_at: str
    notify_mode: str = DEFAULT_NOTIFY_MODE
    # The bot's language (TT-24): the person's choice (en / uk / ru, None until
    # made) and the last `language_code` Telegram reported. app/bot/i18n/
    # turns them into the language a text goes out in.
    lang: str | None = None
    telegram_lang: str | None = None
    # A Telegram profile photo is stored for this person (TT-14, app/avatars.py).
    has_avatar: bool = False
    # Where their notifications go (TT-67): `telegram`, `teams` or `both`.
    notify_outlets: str = DEFAULT_NOTIFY_OUTLETS

    @property
    def is_active(self) -> bool:
        return self.state == "active"

    @property
    def is_admin(self) -> bool:
        return self.role == "admin"

    @classmethod
    def from_row(cls, row: sqlite3.Row) -> User:
        columns = row.keys()
        return cls(
            id=int(row["id"]),
            name=str(row["name"]),
            username=row["username"],
            role=str(row["role"]),
            state=str(row["state"]),
            telegram_id=row["telegram_id"],
            phone=row["phone"],
            created_at=str(row["created_at"]),
            notify_mode=str(row["notify_mode"]),
            # Absent on a DB before migration 9 (a test pinned to an older schema).
            lang=row["lang"] if "lang" in columns else None,
            telegram_lang=row["telegram_lang"] if "telegram_lang" in columns else None,
            # Absent before migration 11.
            has_avatar=bool(row["has_avatar"]) if "has_avatar" in columns else False,
            # Absent before migration 21.
            notify_outlets=str(row["notify_outlets"])
            if "notify_outlets" in columns
            else DEFAULT_NOTIFY_OUTLETS,
        )

    def public(self) -> dict[str, Any]:
        """API `User`: id, name, username|null, role, state, has_avatar."""
        return {
            "id": self.id,
            "name": self.name,
            "username": self.username,
            "role": self.role,
            "state": self.state,
            "has_avatar": self.has_avatar,
        }


def get_user(conn: sqlite3.Connection, user_id: int) -> User | None:
    row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
    return User.from_row(row) if row else None


def get_user_by_telegram_id(conn: sqlite3.Connection, telegram_id: int) -> User | None:
    row = conn.execute("SELECT * FROM users WHERE telegram_id = ?", (telegram_id,)).fetchone()
    return User.from_row(row) if row else None


def get_user_by_phone(conn: sqlite3.Connection, phone: str) -> User | None:
    row = conn.execute("SELECT * FROM users WHERE phone = ?", (phone,)).fetchone()
    return User.from_row(row) if row else None


# --- the name a person gives themselves (TT-52) ---------------------------------------------

# The owner, 2026-09-24: "someone may not want to sound in English the way they are written
# now". One rule for every door (`PATCH /api/me`, the bot's /name): trimmed, 2 to 40
# characters, one line, at least one letter. The name is set once at creation (the bot's
# first contact, the Monday import, an admin) and the bot never writes over a stored one
# (app/bot/access.py keeps a non-empty name), so a name the person chose stays theirs.
NAME_MIN = 2
NAME_MAX = 40
# The rule in words for the API's 400 (the dashboard and the bot say it in the person's
# language: the `name.*` texts).
NAME_RULE = "2 to 40 characters on one line, with at least one letter"
# What a name may not hold (Unicode categories): control characters (a newline, a tab),
# line and paragraph separators, lone surrogates (SQLite cannot store them) and invisible
# format characters (a right-to-left override would make a name read backwards in a
# colleague's table); the two joiners some scripts and emoji need are kept.
_NAME_REFUSED = frozenset({"Cc", "Cf", "Cs", "Zl", "Zp"})
_NAME_JOINERS = frozenset({"\u200c", "\u200d"})


def has_refused_character(text: str) -> bool:
    """Whether `text` holds a character a name may not (a control character, a line or
    paragraph separator, a lone surrogate, an invisible format character; the two joiners
    aside). TT-38a's status names follow the same rule (app/statuses.py)."""
    return any(unicodedata.category(ch) in _NAME_REFUSED and ch not in _NAME_JOINERS for ch in text)


def clean_name(value: object) -> str | None:
    """`value` as the name a person gives themselves, trimmed; None when it breaks the
    rule (not text, shorter than 2 or longer than 40 characters once trimmed, more than
    one line, an invisible character, no letter at all: digits or punctuation only)."""
    if not isinstance(value, str):
        return None
    name = value.strip()
    if not NAME_MIN <= len(name) <= NAME_MAX:
        return None
    if has_refused_character(name):
        return None
    if not any(ch.isalpha() for ch in name):
        return None
    return name


def set_notify_outlets(conn: sqlite3.Connection, user_id: int, outlets: str) -> None:
    """Store where a person's notifications go (TT-67; one of NOTIFY_OUTLETS, the caller
    checked it and, for `teams` / `both`, that the person has a live Teams chat)."""
    with conn:
        conn.execute("UPDATE users SET notify_outlets = ? WHERE id = ?", (outlets, user_id))


def set_name(conn: sqlite3.Connection, user_id: int, name: str) -> None:
    """Store a name `clean_name` gave. No task event (a name is not a task's change): every
    list, task and history line reads the name from this row when it is asked for."""
    with conn:
        conn.execute("UPDATE users SET name = ? WHERE id = ?", (name, user_id))


# --- who can be given a task (TT-60) ---------------------------------------------------

# The allowlisted team is the team (owner, 2026-09-24 ~21:50). NAMEABLE_SQL: a row whose
# username is on the allowlist (the row the Monday import made, or one an admin created).
# Only such a row, or an active person, is ever named to a member: a stranger who wrote
# to the bot and waits for an admin, or a row the import kept by name alone, is nobody in
# every answer (review MF1). ASSIGNABLE_SQL: an active person, or a `pending` teammate
# (listed with `state: "pending"`); a disabled one never. The allowlist stores usernames
# lower-case without `@` (app/allowlist.py); Telegram usernames are ASCII, so SQLite's
# `lower()` folds them like `normalize_username` does. `u` is the users table's alias.
NAMEABLE_SQL = (
    "(u.username IS NOT NULL AND EXISTS (SELECT 1 FROM allowlist a "
    "WHERE a.kind = 'username' AND a.value = lower(u.username)))"
)
ASSIGNABLE_SQL = f"(u.state = 'active' OR (u.state = 'pending' AND {NAMEABLE_SQL}))"


def list_assignable_users(conn: sqlite3.Connection) -> list[User]:
    """The people a task can go to: active ones and pending teammates, by name."""
    rows = conn.execute(
        f"SELECT u.* FROM users u WHERE {ASSIGNABLE_SQL} ORDER BY casefold(u.name), u.id"
    ).fetchall()
    return [User.from_row(row) for row in rows]


def list_unassignable_users(conn: sqlite3.Connection) -> list[User]:
    """The teammates (a username on the allowlist) a task cannot go to, by name: today
    the ones who left (disabled), since a pending teammate is assignable. Nobody else:
    the answers that say why never name a stranger."""
    rows = conn.execute(
        f"SELECT u.* FROM users u WHERE {NAMEABLE_SQL} AND NOT {ASSIGNABLE_SQL} "
        "ORDER BY casefold(u.name), u.id"
    ).fetchall()
    return [User.from_row(row) for row in rows]


def is_assignable(conn: sqlite3.Connection, user_id: int) -> bool:
    row = conn.execute(
        f"SELECT 1 FROM users u WHERE u.id = ? AND {ASSIGNABLE_SQL}", (user_id,)
    ).fetchone()
    return row is not None


def is_nameable(conn: sqlite3.Connection, user_id: int) -> bool:
    """Whether an answer may name this person (an active one, or a username on the
    allowlist); anyone else is answered as if the id held nobody."""
    row = conn.execute(
        f"SELECT 1 FROM users u WHERE u.id = ? AND (u.state = 'active' OR {NAMEABLE_SQL})",
        (user_id,),
    ).fetchone()
    return row is not None


def not_in_team(user_id: int) -> str:
    """The refusal of an id that names nobody: no such row, or one the tracker does not
    name (the same words either way, so walking the ids tells nothing)."""
    return f"user {user_id} is not in the team"


def unassignable_reason(user: User, *, by_id: bool = False) -> str:
    """Why a teammate (`list_unassignable_users`) cannot be given a task: they left.
    `by_id`: the person as the API was given them, `user 7 (@x)`."""
    who = f"@{user.username}" if user.username else user.name
    if by_id:
        who = f"user {user.id} ({who})"
    if user.state == "disabled":
        return f"{who} left the team"
    return f"{who} cannot be given a task now"  # no such teammate today; never a stranger


# --- how a line names a person -------------------------------------------------------

# A surname starting with one of these (the Latin spelling of one Cyrillic
# letter) keeps it whole in the initial: Kharchenko -> Kh., Shevchuk -> Sh.
_SURNAME_DIGRAPHS = ("shch", "kh", "zh", "ch", "sh", "ts")


def _surname_initial(surname: str) -> str:
    lowered = surname.casefold()
    for digraph in _SURNAME_DIGRAPHS:
        if lowered.startswith(digraph):
            return surname[: len(digraph)]
    return surname[:1]


def display_names(people: Iterable[User]) -> dict[int, str]:
    """How the wizard (and, through `first_names`, a message) names each person:
    {user id: label}.

    The name as it is, unless another of `people` has the same first name
    (two people called Ivan): then "first name + surname
    initial" (Ivan Kh., Ivan Sh.), or the @username (else #id) when there
    is no surname. A label that still collides gets the @username (or #id) added.
    """
    everyone = list(people)
    firsts = Counter((p.name.split() or [p.name])[0].casefold() for p in everyone)
    labels: dict[int, str] = {}
    for person in everyone:
        words = person.name.split()
        first = words[0] if words else person.name
        if firsts[first.casefold()] < 2:
            labels[person.id] = person.name
        elif len(words) > 1:
            labels[person.id] = f"{first} {_surname_initial(words[-1])}."
        else:
            extra = f"@{person.username}" if person.username else f"#{person.id}"
            labels[person.id] = f"{first} {extra}"
    taken = Counter(labels.values())
    for person in everyone:
        if taken[labels[person.id]] > 1:
            extra = f"@{person.username}" if person.username else f"#{person.id}"
            if extra not in labels[person.id]:
                labels[person.id] += f" {extra}"
    return labels


def first_names(people: Iterable[User]) -> dict[int, str]:
    """How a short line names each person (TT-39, `/tasks`' "from Ann"):
    the first name, or `display_names`' label when two of `people` share it
    (Ivan Kh., Ivan Sh.)."""
    everyone = list(people)
    labels = display_names(everyone)
    firsts = Counter((p.name.split() or [p.name])[0].casefold() for p in everyone)
    for person in everyone:
        words = person.name.split()
        if words and firsts[words[0].casefold()] < 2:
            labels[person.id] = words[0]
    return labels
