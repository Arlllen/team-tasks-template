"""The Microsoft sign-in's HTTP side (TT-102; the flow and its checks: app/microsoft.py).

- `GET /auth/options`: what the signed-out card offers, `{"microsoft": true|false}`.
- `GET /auth/microsoft?next=<dashboard address>`: a new flow in the signed cookie, 302
  to the tenant's authorize endpoint. A `next` that is not a dashboard address
  (app/login_intents.py `safe_next`) is dropped: the sign-in lands on `/`.
- `GET /auth/microsoft/callback`: the flow checked and spent, the code redeemed, the
  claims and the email's domain checked, then app/microsoft.py `resolve`: a session and
  303 to the flow's `next` (checked again) or `/`; else a small page in the person's
  language with a way back (app/pages.py `microsoft_page`). The flow cookie is cleared
  on every answer.

Both `/auth/microsoft*` routes are 404 while the sign-in is off (any MS_* variable
missing). A person who signs up waits as `pending`; the admins are told in Telegram once,
with `/approve <email>`, after the response.
"""

from __future__ import annotations

import hmac
import logging
import sqlite3

from fastapi import APIRouter, BackgroundTasks, Request, Response
from fastapi.responses import RedirectResponse

from app.auth import (
    COOKIE_NAME,
    create_session,
    end_session,
    hash_token,
    lookup_session,
    set_session_cookie,
)
from app.bot.access import admins
from app.bot.i18n import DEFAULT_LANG, derive_lang, t
from app.bot.language import user_lang
from app.config import Settings
from app.deps import Conn, NotifierDep, SettingsDep
from app.errors import ApiError
from app.events import Notifier
from app.login_intents import safe_next
from app.microsoft import (
    FLOW_COOKIE,
    FLOW_PATH,
    FLOW_TTL_SECONDS,
    Flow,
    Identity,
    SignInError,
    authorize_url,
    check_claims,
    domain_allowed,
    flow_cookie,
    new_flow,
    read_flow,
    redeem_code,
    resolve,
    spend_state,
)
from app.pages import bot_login_url, microsoft_page, not_approved_page
from app.users import User

log = logging.getLogger(__name__)

router = APIRouter()


def _require_on(settings: Settings) -> None:
    if not settings.microsoft_on:
        raise ApiError(404, "not_found", "not found")


def _browser_lang(request: Request) -> str:
    first = request.headers.get("accept-language", "").split(",", 1)[0].split(";", 1)[0]
    return derive_lang(first) or DEFAULT_LANG


def _forget_flow(response: Response, settings: Settings) -> Response:
    response.delete_cookie(
        FLOW_COOKIE, path=FLOW_PATH, httponly=True, samesite="lax", secure=settings.secure_cookies
    )
    response.headers["Cache-Control"] = "no-store"
    return response


@router.get("/auth/options")
def options(settings: SettingsDep) -> dict[str, bool]:
    """The signed-out card's ways in besides Telegram."""
    return {"microsoft": settings.microsoft_on}


@router.get(FLOW_PATH)
def start(request: Request, conn: Conn, settings: SettingsDep) -> Response:
    _require_on(settings)
    # The session this start was made under (its hash, never the cookie): only it may
    # have the account linked (a "connect"); a session that appears later never does.
    token = request.cookies.get(COOKIE_NAME)
    user = lookup_session(conn, token) if token else None
    session = hash_token(token) if token and user is not None and user.is_active else None
    flow = new_flow(safe_next(request.query_params.get("next")), session=session)
    response = RedirectResponse(authorize_url(settings, flow), status_code=302)
    response.set_cookie(
        FLOW_COOKIE,
        flow_cookie(settings, flow),
        max_age=FLOW_TTL_SECONDS,
        path=FLOW_PATH,
        httponly=True,
        samesite="lax",
        secure=settings.secure_cookies,
    )
    response.headers["Cache-Control"] = "no-store"
    return response


def _bot_url(request: Request, settings: Settings) -> str:
    learned = getattr(request.app.state, "bot_username", None)
    return bot_login_url(learned if isinstance(learned, str) and learned else settings.bot_username)


def _signed_in(conn: sqlite3.Connection, request: Request, flow: Flow) -> User | None:
    """The active person whose session started this flow and is still this browser's;
    None otherwise (the sign-in then goes as a signed-out one)."""
    token = request.cookies.get(COOKIE_NAME)
    if not token or flow.session is None:
        return None
    if not hmac.compare_digest(hash_token(token).encode(), flow.session.encode()):
        return None
    user = lookup_session(conn, token)
    return user if user is not None and user.is_active else None


def _tell(notifier: Notifier, admin: User, text: str) -> None:
    try:
        notifier.send(admin, text)
    except Exception as exc:  # a lost message must not surface anywhere else
        log.warning("microsoft: could not tell admin #%d: %s", admin.id, type(exc).__name__)


def _tell_admins(
    conn: sqlite3.Connection,
    notifier: Notifier,
    background: BackgroundTasks,
    person: User,
    identity: Identity,
) -> None:
    """The bot's access request, for a Microsoft sign-up: each active admin in the bot,
    in their language, `/approve <email>` to tap."""
    targets = [a for a in admins(conn) if a.is_active and a.telegram_id is not None]
    if not targets:
        log.warning("a Microsoft access request arrived but no admin can be told")
    for admin in targets:
        text = t(user_lang(admin), "admin.request_ms", who=person.name, email=identity.email)
        background.add_task(_tell, notifier, admin, text)


@router.get(f"{FLOW_PATH}/callback")
def callback(
    request: Request,
    conn: Conn,
    settings: SettingsDep,
    notifier: NotifierDep,
    background: BackgroundTasks,
) -> Response:
    _require_on(settings)
    lang = _browser_lang(request)
    flow = read_flow(settings, request.cookies.get(FLOW_COOKIE))
    state = request.query_params.get("state", "")
    if flow is None or not hmac.compare_digest(state.encode(), flow.state.encode()):
        log.warning("microsoft sign-in refused: no flow or a state mismatch")
        return _forget_flow(microsoft_page("failed", "/", lang), settings)
    back = safe_next(flow.next) or "/"
    if not spend_state(flow):
        log.warning("microsoft sign-in refused: the flow was used already")
        return _forget_flow(microsoft_page("failed", back, lang), settings)
    code = request.query_params.get("code")
    if not code or request.query_params.get("error"):
        log.info("microsoft sign-in ended without a code")
        return _forget_flow(microsoft_page("failed", back, lang), settings)
    transport = getattr(request.app.state, "microsoft_transport", None)
    try:
        identity = check_claims(settings, redeem_code(settings, flow, code, transport), flow)
    except SignInError as exc:
        log.warning("microsoft sign-in refused: %s", exc.reason)
        return _forget_flow(microsoft_page("failed", back, lang), settings)
    if not domain_allowed(settings, identity.email):
        log.warning("microsoft sign-in refused: the email's domain is not allowed")
        return _forget_flow(microsoft_page("domain", back, lang), settings)
    signed_in = _signed_in(conn, request, flow)
    outcome = resolve(conn, identity, signed_in)
    if outcome.user is not None and (outcome.user.lang or outcome.user.telegram_lang):
        lang = user_lang(outcome.user)  # their choice or their Telegram's, else the browser's
    if outcome.kind == "in" and outcome.user is not None:
        response = RedirectResponse(back, status_code=303)
        if signed_in is None or signed_in.id != outcome.user.id:
            old = request.cookies.get(COOKIE_NAME)
            if old:  # another person's session in this browser ends, not left alive
                end_session(conn, old)
            set_session_cookie(response, settings, create_session(conn, outcome.user.id))
        log.info("user #%d signed in with Microsoft", outcome.user.id)
        return _forget_flow(response, settings)
    if outcome.kind == "taken":
        return _forget_flow(microsoft_page("taken", back, lang), settings)
    if outcome.kind == "pending" and outcome.user is not None:
        if outcome.new:
            log.info("user #%d waits for an admin (Microsoft)", outcome.user.id)
            _tell_admins(conn, notifier, background, outcome.user, identity)
        return _forget_flow(microsoft_page("waiting", back, lang), settings)
    return _forget_flow(not_approved_page(_bot_url(request, settings), lang), settings)
