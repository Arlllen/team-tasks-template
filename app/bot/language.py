"""Where a person's language lives, and which one a message goes out in (TT-24).

The owner's rule (2026-09-24): the language is an explicit choice, asked at
first contact and changed with `/language`; until a person has chosen,
Telegram's `language_code` decides (uk -> uk, ru -> ru, else en).

Storage (migration 9, app/db.py):

- the choice of a person with a users row: `users.lang`;
- the last `language_code` Telegram reported: `users.telegram_lang`,
  refreshed on every message and button (app/bot/access.py);
- the choice of a person WITHOUT a users row yet (a stranger at the gate,
  before the phone step creates the row): `bot_language.lang`, keyed by the
  Telegram id, copied into `users.lang` when the row appears
  (`access.admit` / `access.register_contact`);
- "the question was shown" (an existing user sees it once):
  `bot_language.asked_at`.

The texts and the dictionaries are in app/bot/i18n/; the question itself
is asked by app/bot/handlers/start_login.py.
"""

from __future__ import annotations

import sqlite3

from app.bot.i18n import LANGS, effective_lang
from app.db import now_iso
from app.users import User

# Language buttons: `lang:<purpose>:<code>`. The purpose says what follows the
# choice: `start` goes on with /start, `login` with /start login (the "back to
# the bot" link of the login pages), `set` only confirms (/language). TT-61:
# `login_<code>` is `login` carrying a login card's destination code
# (app/login_intents.py), 30 bytes of Telegram's 64 for the whole callback.
LANG_CALLBACK_PREFIX = "lang:"
PURPOSES: tuple[str, ...] = ("start", "login", "set")


def _row(conn: sqlite3.Connection, telegram_id: int) -> sqlite3.Row | None:
    row: sqlite3.Row | None = conn.execute(
        "SELECT lang, asked_at FROM bot_language WHERE telegram_id = ?", (telegram_id,)
    ).fetchone()
    return row


def pending_choice(conn: sqlite3.Connection, telegram_id: int) -> str | None:
    """A language chosen by this Telegram account before it had a users row."""
    row = _row(conn, telegram_id)
    value = row["lang"] if row is not None else None
    return value if value in LANGS else None


def was_asked(conn: sqlite3.Connection, telegram_id: int) -> bool:
    row = _row(conn, telegram_id)
    return row is not None and row["asked_at"] is not None


def mark_asked(conn: sqlite3.Connection, telegram_id: int) -> None:
    now = now_iso()
    with conn:
        conn.execute(
            "INSERT INTO bot_language (telegram_id, asked_at, updated_at) VALUES (?, ?, ?) "
            "ON CONFLICT (telegram_id) DO UPDATE SET asked_at = excluded.asked_at, "
            "updated_at = excluded.updated_at",
            (telegram_id, now, now),
        )


def store_choice(conn: sqlite3.Connection, telegram_id: int, user: User | None, lang: str) -> None:
    """The person's choice: on their users row, or (no row yet) in `bot_language`."""
    if lang not in LANGS:
        raise ValueError(f"unknown language {lang!r}")
    with conn:
        if user is not None:
            conn.execute("UPDATE users SET lang = ? WHERE id = ?", (lang, user.id))
        else:
            now = now_iso()
            conn.execute(
                "INSERT INTO bot_language (telegram_id, lang, updated_at) VALUES (?, ?, ?) "
                "ON CONFLICT (telegram_id) DO UPDATE SET lang = excluded.lang, "
                "updated_at = excluded.updated_at",
                (telegram_id, lang, now),
            )


def user_lang(user: User) -> str:
    """The language a text to this user goes out in (notifications, admin notes)."""
    return effective_lang(user.lang, user.telegram_lang)


def resolve_lang(
    conn: sqlite3.Connection, telegram_id: int, language_code: str | None, user: User | None
) -> str:
    """The language of a reply to the person writing now."""
    if user is not None:
        return effective_lang(user.lang, user.telegram_lang or language_code)
    return effective_lang(pending_choice(conn, telegram_id), language_code)


def should_ask(conn: sqlite3.Connection, telegram_id: int, user: User | None) -> bool:
    """Whether `/start` begins with the language question.

    Not once a choice exists. A stranger or a pending person: until they choose
    (the gatekeeper waits for the tap). An existing user without a choice:
    once; every other command meanwhile answers in the derived language.
    """
    if user is not None and user.lang is not None:
        return False
    if user is None:
        return pending_choice(conn, telegram_id) is None
    if user.state == "pending":
        return True
    return not was_asked(conn, telegram_id)
