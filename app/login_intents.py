"""Where a person without a session wanted to go (TT-61): the login intent.

A task link opened without a session shows the dashboard's login card. Its
"Sign in with Telegram" button carries the destination into the bot as
`t.me/<bot>?start=login_<code>`: the page asks for a code (`POST
/auth/bot-link`, app/auth_routes.py), the bot's `/start login_<code>` looks the
code up here, the login link it mints carries the destination
(`login_links.next`), and that link's POST redirects there, in whichever
browser opens it. Before TT-61 the destination lived only in the browser that
opened the task link, and a sign-in finished in another one (Telegram's
in-app browser against the system one) landed on `/`.

The destination is a RELATIVE dashboard address, checked by `safe_next` on the
way in AND on the way out: `/?` and then only the dashboard's four place keys,
each once, with values the dashboard itself reads (app/static/js/views.js:
`board` a slug, `view` mine / asked, `tab` open / done, `task` 1-18 ASCII
digits). Anything else (an absolute URL, another host, `//`, a path, an
unknown key) is not a destination. The code is random, names a place and
grants nothing, so it is stored as it is; it lives 60 minutes like a login
link, and its row is never needed after that (expired rows are cleared on the
next create). Neither intents nor login links are in the backup image.
"""

from __future__ import annotations

import re
import secrets
import sqlite3
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qsl, urlencode

from app.boards import BOARD_NAME_MAX
from app.config import LOGIN_LINK_TTL_MIN
from app.db import now_iso, to_iso

# The bot's `/start` payload is `login_<code>`: Telegram carries up to 64
# characters of `A-Za-z0-9_-`; 12 random bytes are 16 url-safe characters.
START_PREFIX = "login_"
_CODE_BYTES = 12
_CODE_RE = re.compile(r"[A-Za-z0-9_-]{1,58}")
# A destination is a short address; the longest real one is a long board slug
# plus a tab and a task id.
NEXT_MAX = 256
# The endpoint needs no session, so the table has a ceiling: a flood of codes
# stops at this many live ones (429), and a person's button then stays the
# plain `?start=login` (the browser's own record still restores the link when
# the sign-in ends in the same browser).
LIVE_INTENTS_MAX = 1000

_SLUG_RE = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
_TASK_RE = re.compile(r"[0-9]{1,18}")


def _board_ok(value: str) -> bool:
    return len(value) <= BOARD_NAME_MAX and _SLUG_RE.fullmatch(value) is not None


# The four keys of a place (views.js `viewSearch` / `readPlace`) and the values
# the dashboard reads for them.
_PLACE_KEYS = {
    "board": _board_ok,
    "view": lambda value: value in ("mine", "asked"),
    "tab": lambda value: value in ("open", "done"),
    "task": lambda value: _TASK_RE.fullmatch(value) is not None,
}


def safe_next(value: object) -> str | None:
    """The destination in its canonical form, or None when it is not one.

    `/?board=general&task=959` -> the same text; `https://...`, `//host`,
    `/elsewhere`, `/?next=...`, `/?task=1&task=2`, `/?` -> None.
    """
    if not isinstance(value, str) or len(value) > NEXT_MAX or not value.startswith("/?"):
        return None
    try:
        pairs = parse_qsl(value[2:], keep_blank_values=True, strict_parsing=True)
    except ValueError:
        return None
    keys = [key for key, _ in pairs]
    if not pairs or len(set(keys)) != len(keys):
        return None
    for key, text in pairs:
        check = _PLACE_KEYS.get(key)
        if check is None or not check(text):
            return None
    return "/?" + urlencode(pairs)


def create_intent(
    conn: sqlite3.Connection, next_path: str, ttl_min: int = LOGIN_LINK_TTL_MIN
) -> str | None:
    """Keep a destination under a new code; the code, or None when the ceiling is reached.

    `next_path` must be what `safe_next` returned (ValueError otherwise).
    """
    if safe_next(next_path) != next_path:
        raise ValueError("not a canonical dashboard destination")
    code = secrets.token_urlsafe(_CODE_BYTES)
    now = datetime.now(UTC)
    with conn:
        conn.execute("DELETE FROM login_intents WHERE expires_at <= ?", (to_iso(now),))
        live = conn.execute("SELECT COUNT(*) FROM login_intents").fetchone()[0]
        if live >= LIVE_INTENTS_MAX:
            return None
        conn.execute(
            "INSERT INTO login_intents (code, next, created_at, expires_at) VALUES (?, ?, ?, ?)",
            (code, next_path, to_iso(now), to_iso(now + timedelta(minutes=ttl_min))),
        )
    return code


def intent_next(conn: sqlite3.Connection, code: str) -> str | None:
    """The destination behind a live code; None for an unknown, malformed or expired one."""
    if _CODE_RE.fullmatch(code) is None:
        return None
    row = conn.execute(
        "SELECT next FROM login_intents WHERE code = ? AND expires_at > ?", (code, now_iso())
    ).fetchone()
    return safe_next(row["next"]) if row else None


def start_payload(code: str) -> str:
    """The bot's `/start` argument for a code: `login_<code>`."""
    return f"{START_PREFIX}{code}"


def parse_start_payload(args: str) -> tuple[bool, str | None]:
    """`/start` arguments -> (wants a login link, the intent code if any).

    `login` -> (True, None); `login_<code>` -> (True, code), a code that is not
    in the payload alphabet -> (True, None) (an unknown code is plain login);
    anything else -> (False, None).
    """
    payload = args.strip()
    if payload.lower() == "login":
        return True, None
    if payload.startswith(START_PREFIX):
        code = payload.removeprefix(START_PREFIX)
        return True, code if _CODE_RE.fullmatch(code) else None
    return False, None
