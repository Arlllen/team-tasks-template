"""Tokens, login links, sessions, api tokens and the auth dependencies.

Every secret handed out is `secrets.token_urlsafe(32)`; only its sha256 hex is
stored. A lookup hashes the presented token and matches the hash.
"""

from __future__ import annotations

import hashlib
import hmac
import math
import secrets
import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Annotated

from fastapi import Depends, Request, Response

from app.boards import Seen, visible_board_ids
from app.config import ADMIN_API_TOKEN_MIN, LOGIN_LINK_TTL_MIN, SESSION_TTL_DAYS, Settings
from app.db import TIMESTAMP_FORMAT, now_iso, to_iso
from app.deps import Conn
from app.errors import ApiError
from app.users import User, get_user

COOKIE_NAME = "tt_session"
LAST_USED_RESOLUTION = timedelta(minutes=5)
API_TOKEN_RATE_WINDOW = timedelta(hours=1)


def new_token() -> str:
    return secrets.token_urlsafe(32)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _in(delta: timedelta) -> str:
    return to_iso(datetime.now(UTC) + delta)


# --- login links -----------------------------------------------------------


def create_login_link(
    conn: sqlite3.Connection,
    user_id: int,
    ttl_min: int = LOGIN_LINK_TTL_MIN,
    next: str | None = None,
) -> str:
    """Issue a login token for a user; returns the clear token.

    It signs in any number of devices until it expires (owner, 2026-12-17:
    "not one-time, working for an hour"): phone first, then the laptop.

    `next` (TT-61): the dashboard address the link's POST lands on, from the
    sign-in button's `login_<code>` (app/login_intents.py); None lands on `/`.
    """
    token = new_token()
    with conn:
        conn.execute(
            "INSERT INTO login_links (token_hash, user_id, created_at, expires_at, next) "
            "VALUES (?, ?, ?, ?, ?)",
            (hash_token(token), user_id, now_iso(), _in(timedelta(minutes=ttl_min)), next),
        )
    return token


def login_url(settings: Settings, token: str) -> str:
    return f"{settings.public_url}/auth/login/{token}"


def peek_login_link(conn: sqlite3.Connection, token: str) -> int | None:
    """The link's user id if it is unexpired; does NOT stamp it.

    `GET /auth/login/<token>` only peeks: Telegram's link preview and other
    prefetchers fetch the URL before the human taps it.
    """
    row = conn.execute(
        "SELECT user_id FROM login_links WHERE token_hash = ? AND expires_at > ?",
        (hash_token(token), now_iso()),
    ).fetchone()
    return int(row["user_id"]) if row else None


def login_link_owner(conn: sqlite3.Connection, token: str) -> int | None:
    """Whose link this is, used or expired alike; None for an unknown token.

    Only for choosing the language of the sign-in pages (TT-24): it grants nothing.
    """
    row = conn.execute(
        "SELECT user_id FROM login_links WHERE token_hash = ?", (hash_token(token),)
    ).fetchone()
    return int(row["user_id"]) if row else None


@dataclass(frozen=True)
class UsedLink:
    """A login link just used: whose it was and where its POST goes (TT-61)."""

    user_id: int
    next: str | None


def login_link_next(conn: sqlite3.Connection, token: str) -> str | None:
    """Where a link was going (TT-61), used or expired alike; None for an unknown token.

    Only for the dead link's way back to the bot (review S2): it grants nothing.
    """
    row = conn.execute(
        "SELECT next FROM login_links WHERE token_hash = ?", (hash_token(token),)
    ).fetchone()
    return row["next"] if row else None


def consume_login_link(conn: sqlite3.Connection, token: str) -> UsedLink | None:
    """Use the link and return it; None if unknown or expired.

    Reusable until it expires (2026-12-17); `used_at` keeps the first use.

    `next` is returned as stored; the caller checks it again (app/login_intents.py
    `safe_next`) before redirecting anywhere.
    """
    now = now_iso()
    with conn:
        cur = conn.execute(
            "UPDATE login_links SET used_at = COALESCE(used_at, ?) "
            "WHERE token_hash = ? AND expires_at > ? "
            "RETURNING user_id, next",
            (now, hash_token(token), now),
        )
        rows = cur.fetchall()  # drain RETURNING before the commit
    return UsedLink(int(rows[0][0]), rows[0][1]) if rows else None


# --- sessions --------------------------------------------------------------


def create_session(conn: sqlite3.Connection, user_id: int) -> str:
    token = new_token()
    with conn:
        conn.execute(
            "INSERT INTO sessions (token_hash, user_id, created_at, expires_at) "
            "VALUES (?, ?, ?, ?)",
            (hash_token(token), user_id, now_iso(), _in(timedelta(days=SESSION_TTL_DAYS))),
        )
    return token


def lookup_session(conn: sqlite3.Connection, token: str) -> User | None:
    row = conn.execute(
        "SELECT user_id FROM sessions WHERE token_hash = ? AND expires_at > ?",
        (hash_token(token), now_iso()),
    ).fetchone()
    return get_user(conn, int(row["user_id"])) if row else None


def end_session(conn: sqlite3.Connection, token: str) -> None:
    """Expire a session now (the row stays as a record)."""
    with conn:
        conn.execute(
            "UPDATE sessions SET expires_at = ? WHERE token_hash = ? AND expires_at > ?",
            (now_iso(), hash_token(token), now_iso()),
        )


def set_session_cookie(response: Response, settings: Settings, token: str) -> None:
    response.set_cookie(
        COOKIE_NAME,
        token,
        max_age=SESSION_TTL_DAYS * 24 * 3600,
        path="/",
        httponly=True,
        samesite="lax",
        secure=settings.secure_cookies,
    )


def clear_session_cookie(response: Response, settings: Settings) -> None:
    response.delete_cookie(
        COOKIE_NAME, path="/", httponly=True, samesite="lax", secure=settings.secure_cookies
    )


# --- api tokens ------------------------------------------------------------


def _insert_api_token(conn: sqlite3.Connection, user_id: int, label: str) -> tuple[str, str]:
    """Insert a fresh token (inside the caller's transaction); returns (token, created_at)."""
    token = new_token()
    created_at = now_iso()
    conn.execute(
        "INSERT INTO api_tokens (token_hash, user_id, label, created_at) VALUES (?, ?, ?, ?)",
        (hash_token(token), user_id, label, created_at),
    )
    return token, created_at


def create_api_token(conn: sqlite3.Connection, user_id: int, label: str) -> str:
    with conn:
        token, _ = _insert_api_token(conn, user_id, label)
    return token


def create_api_token_limited(
    conn: sqlite3.Connection,
    user_id: int,
    label: str,
    per_hour: int,
    counted: Sequence[str] = (),
) -> tuple[str, str]:
    """`create_api_token` with a ceiling: (token, created_at), or 429 `too_many_requests`.

    The ceiling counts the person's tokens created in the last hour (revoked
    ones too: minted is minted) whose label is `label` or one of `counted`, so
    each door that mints keeps its own label, and doors that share a ceiling
    name each other's labels (the website's `POST /api/me/api-token`, TT-32,
    and its agent kit, TT-41, count `website` and `kit` together).
    The count and the insert share one `BEGIN IMMEDIATE` transaction: parallel
    calls cannot slip past the ceiling. Retry-After says when the oldest of them
    leaves the window.
    """
    labels = sorted({label, *counted})
    marks = ", ".join("?" for _ in labels)
    now = datetime.now(UTC)
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        rows = conn.execute(
            f"SELECT created_at FROM api_tokens WHERE user_id = ? AND label IN ({marks}) "
            "AND created_at > ? ORDER BY created_at",
            (user_id, *labels, to_iso(now - API_TOKEN_RATE_WINDOW)),
        ).fetchall()
        if len(rows) >= per_hour:
            oldest = datetime.strptime(rows[0]["created_at"], TIMESTAMP_FORMAT).replace(tzinfo=UTC)
            wait = max(1, math.ceil((oldest + API_TOKEN_RATE_WINDOW - now).total_seconds()))
            raise ApiError(
                429,
                "too_many_requests",
                f"at most {per_hour} new API tokens an hour here; "
                f"try again in {math.ceil(wait / 60)} min",
                headers={"Retry-After": str(wait)},
            )
        return _insert_api_token(conn, user_id, label)


def count_live_api_tokens(conn: sqlite3.Connection, user_id: int) -> int:
    """How many of the person's api tokens still work (not revoked; they never expire)."""
    row = conn.execute(
        "SELECT COUNT(*) FROM api_tokens WHERE user_id = ? AND revoked_at IS NULL", (user_id,)
    ).fetchone()
    return int(row[0])


def lookup_api_token(conn: sqlite3.Connection, token: str) -> User | None:
    """Resolve a bearer token to its owner and stamp `last_used_at`.

    The stamp is refreshed at most every `LAST_USED_RESOLUTION`, so a busy agent
    does not turn every read into a write.
    """
    token_hash = hash_token(token)
    row = conn.execute(
        "SELECT id, user_id, last_used_at FROM api_tokens "
        "WHERE token_hash = ? AND revoked_at IS NULL",
        (token_hash,),
    ).fetchone()
    if not row:
        return None
    stale_before = to_iso(datetime.now(UTC) - LAST_USED_RESOLUTION)
    if row["last_used_at"] is None or row["last_used_at"] < stale_before:
        with conn:
            conn.execute(
                "UPDATE api_tokens SET last_used_at = ? WHERE id = ?", (now_iso(), row["id"])
            )
    return get_user(conn, int(row["user_id"]))


# --- dependencies ----------------------------------------------------------


def _unauthorized(message: str) -> ApiError:
    return ApiError(401, "unauthorized", message)


def _bearer(request: Request) -> str | None:
    header = request.headers.get("authorization")
    if header is None:
        return None
    scheme, _, value = header.partition(" ")
    if scheme.lower() != "bearer" or not value.strip():
        raise _unauthorized("Authorization header must be 'Bearer <token>'")
    return value.strip()


def current_user(request: Request, conn: Conn) -> User:
    """The caller: bearer api token first, then the session cookie. Active users only."""
    bearer = _bearer(request)
    if bearer is not None:
        user = lookup_api_token(conn, bearer)
        if user is None:
            raise _unauthorized("invalid or revoked api token")
    else:
        cookie = request.cookies.get(COOKIE_NAME)
        if not cookie:
            raise _unauthorized("sign in first: bearer token or session cookie required")
        user = lookup_session(conn, cookie)
        if user is None:
            raise _unauthorized("session expired or invalid, sign in again")
    if not user.is_active:
        raise _unauthorized(f"user is {user.state}, not active")
    return user


CurrentUser = Annotated[User, Depends(current_user)]


def by_bearer(request: Request) -> bool:
    """Whether the caller authenticated with a bearer (it wins over a cookie sent alongside).

    Call it after `current_user` has accepted the request (a malformed header is
    its 401 first): the agent kit mints a key for a session, never for a bearer
    (TT-41).
    """
    return _bearer(request) is not None


def seen_boards(request: Request, user: CurrentUser, conn: Conn) -> Seen:
    """TT-93: the boards this request sees (app/boards.py `visible_board_ids`): a bearer
    the public boards only, a session its private ones too, the admin's session all."""
    return visible_board_ids(conn, user, by_bearer(request))


SeenBoards = Annotated[Seen, Depends(seen_boards)]


def session_user(request: Request, user: CurrentUser) -> User:
    """The caller signed in on the website (the session cookie); a bearer is refused.

    For the calls an api token must not make, like minting another api token
    (TT-32): an agent holding a bearer could otherwise multiply it. Anonymous,
    invalid and inactive callers get `current_user`'s 401 first; a valid bearer
    (it wins over a cookie sent alongside) gets 403 `session_required`.
    """
    if _bearer(request) is not None:
        raise ApiError(
            403,
            "session_required",
            "sign in on the website for this: an API token cannot be used here",
        )
    return user


SessionUser = Annotated[User, Depends(session_user)]


def current_admin(user: CurrentUser) -> User:
    if not user.is_admin:
        raise ApiError(403, "forbidden", "admin role required")
    return user


AdminUser = Annotated[User, Depends(current_admin)]


# --- the import-night bootstrap bearer (TT-06, TT-68) --------------------------------


def _bootstrap_admin(request: Request, conn: Conn) -> User | None:
    """The first active admin when the bearer is `ADMIN_API_TOKEN`, else None.

    Only the routes that ask for `BootstrapReader` / `BackupCaller` look at it
    (the manual backup, `GET /api/users`, `GET /api/boards`); for every other
    route that bearer is an unknown api token (401). The compare is
    constant-time; the token is never logged.
    """
    settings = request.app.state.settings
    expected = settings.admin_api_token if isinstance(settings, Settings) else ""
    if len(expected) < ADMIN_API_TOKEN_MIN:
        return None
    presented = _bearer(request)
    if presented is None or not hmac.compare_digest(
        presented.encode("utf-8"), expected.encode("utf-8")
    ):
        return None
    row = conn.execute(
        "SELECT * FROM users WHERE role = 'admin' AND state = 'active' ORDER BY id LIMIT 1"
    ).fetchone()
    if row is None:
        raise _unauthorized("ADMIN_API_TOKEN is set but there is no active admin")
    return User.from_row(row)


def current_user_or_bootstrap(request: Request, conn: Conn) -> User:
    return _bootstrap_admin(request, conn) or current_user(request, conn)


def admin_or_bootstrap(request: Request, conn: Conn) -> User:
    """The manual backup's door (TT-103): an admin's session or api token, or the import
    night's bootstrap bearer (acting as the first active admin). No token or an unknown
    one is `current_user`'s 401; a member, 403 `forbidden`."""
    user = _bootstrap_admin(request, conn) or current_user(request, conn)
    if not user.is_admin:
        raise ApiError(403, "forbidden", "admin role required")
    return user


BootstrapReader = Annotated[User, Depends(current_user_or_bootstrap)]
BackupCaller = Annotated[User, Depends(admin_or_bootstrap)]
