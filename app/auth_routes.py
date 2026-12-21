"""Browser auth: the login-link page, consuming the link, log out.

`GET /auth/login/{token}` never consumes the link: Telegram's link preview and
other prefetchers fetch URLs before a human taps them, and a link that burned
on GET would be dead on arrival. The GET renders a page with a Continue button
(a form POST to the same URL); the POST uses the link (any number of times
until it expires, 2026-12-17: phone then laptop), sets the
session cookie and redirects with 303: to the link's `next` (TT-61, a
relative dashboard address that passes app/login_intents.py `safe_next` once
more here), else to `/`. Failures on either method are small HTML pages: 410
for an expired/unknown link, 403 for a user who is not active; both carry
a button back to the bot (`https://t.me/<bot>?start=login`, the username from
getMe at startup, else BOT_USERNAME; `?start=login_<code>` with a fresh code
when the dead link had a `next`, TT-61 review S2).

`POST /auth/bot-link` (TT-61) is the login card's way to carry a task link into
the bot: no session needed, the body names the destination, the answer is the
sign-in button's `t.me/<bot>?start=login_<code>`.

Every page speaks the language of the person the link belongs to (TT-24:
their choice, else their Telegram's, else English), used and expired links
included; for a token nobody owns, the browser's first `Accept-Language`
decides the same way (uk -> uk, ru -> ru, else en).
"""

from __future__ import annotations

import sqlite3
from typing import Annotated, Any

from fastapi import APIRouter, Body, Request, Response
from fastapi.responses import RedirectResponse

from app.auth import (
    COOKIE_NAME,
    clear_session_cookie,
    consume_login_link,
    create_session,
    end_session,
    login_link_next,
    login_link_owner,
    peek_login_link,
    set_session_cookie,
)
from app.bot.i18n import DEFAULT_LANG, derive_lang
from app.bot.language import user_lang
from app.deps import Conn, SettingsDep
from app.errors import ApiError, bad_request
from app.login_intents import create_intent, safe_next, start_payload
from app.pages import bot_login_url, link_expired_page, login_confirm_page, not_approved_page
from app.users import User, get_user

router = APIRouter()

JsonObject = Annotated[dict[str, Any], Body()]


def _bot_url(request: Request, payload: str = "login") -> str:
    """Back to the bot: the username getMe gave at startup, else BOT_USERNAME."""
    learned = getattr(request.app.state, "bot_username", None)
    fallback: str = request.app.state.settings.bot_username
    return bot_login_url(learned if isinstance(learned, str) and learned else fallback, payload)


def _page_lang(conn: sqlite3.Connection, token: str, request: Request) -> str:
    """The language of the sign-in pages for this token."""
    owner_id = login_link_owner(conn, token)
    owner = get_user(conn, owner_id) if owner_id is not None else None
    if owner is not None:
        return user_lang(owner)
    first = request.headers.get("accept-language", "").split(",", 1)[0].split(";", 1)[0]
    return derive_lang(first) or DEFAULT_LANG


def _way_back(request: Request, conn: sqlite3.Connection, token: str) -> str:
    """The 410 / 403 pages' button to the bot. TT-61 (review S2): a dead link that was
    going somewhere keeps its place, a fresh code for its `next` (`start=login_<code>`),
    so the second round still lands on the task; else, or with the table full, `login`."""
    target = safe_next(login_link_next(conn, token))
    code = create_intent(conn, target) if target else None
    return _bot_url(request, start_payload(code) if code else "login")


def _link_user(
    conn: sqlite3.Connection, token: str, request: Request, lang: str
) -> User | Response:
    """The active user behind a valid link, or the HTML page to answer with."""
    user_id = peek_login_link(conn, token)
    if user_id is None:
        return link_expired_page(_way_back(request, conn, token), lang)
    user = get_user(conn, user_id)
    if user is None or not user.is_active:
        return not_approved_page(_way_back(request, conn, token), lang)
    return user


@router.get("/auth/login/{token}")
def login_page(token: str, request: Request, conn: Conn) -> Response:
    lang = _page_lang(conn, token, request)
    checked = _link_user(conn, token, request, lang)
    if isinstance(checked, Response):
        return checked
    return login_confirm_page(lang)


@router.post("/auth/login/{token}")
def login(token: str, request: Request, conn: Conn, settings: SettingsDep) -> Response:
    lang = _page_lang(conn, token, request)
    checked = _link_user(conn, token, request, lang)
    if isinstance(checked, Response):
        return checked
    used = consume_login_link(conn, token)
    if used is None:  # it expired a moment ago
        return link_expired_page(_way_back(request, conn, token), lang)
    # TT-61: the place the person opened before signing in; never an absolute URL,
    # another host or `//` (a `next` that is not a dashboard address lands on `/`).
    response = RedirectResponse(safe_next(used.next) or "/", status_code=303)
    set_session_cookie(response, settings, create_session(conn, checked.id))
    return response


@router.post("/auth/bot-link", status_code=201)
def bot_link(request: Request, conn: Conn, body: JsonObject) -> dict[str, str]:
    """TT-61: the login card's sign-in button for a task link opened without a session.

    `{"next": "/?board=general&task=959"}` -> 201
    `{"url": "https://t.me/<bot>?start=login_<code>"}`; a `next` that is not a
    dashboard address is 400 `bad_next`, a full table 429 (app/login_intents.py).
    """
    if set(body) != {"next"}:
        raise bad_request("bad_request", 'the body must be {"next": "/?<the dashboard address>"}')
    target = safe_next(body["next"])
    if target is None:
        raise bad_request(
            "bad_next", "next must be a dashboard address: /? and board, view, tab, task"
        )
    code = create_intent(conn, target)
    if code is None:
        raise ApiError(
            429, "too_many_requests", "too many sign-ins in flight", headers={"Retry-After": "60"}
        )
    return {"url": _bot_url(request, start_payload(code))}


@router.post("/auth/logout", status_code=204)
def logout(request: Request, conn: Conn, settings: SettingsDep) -> Response:
    token = request.cookies.get(COOKIE_NAME)
    if token:
        end_session(conn, token)
    response = Response(status_code=204)
    clear_session_cookie(response, settings)
    return response
