"""`GET /api/me` and `PATCH /api/me`: the caller, with their own settings.

`GET` is the public User plus the caller's own `notify_mode`, `lang` (the
language they chose, in the bot or on the dashboard; null until they choose)
and `effective_lang` (what they are served: the choice, else the language
of their Telegram app, uk -> uk, ru -> ru, anything else -> en; TT-24).
`PATCH` stores the choice: `{"lang": "en" | "uk" | "ru"}`, or the name the team
sees (TT-52): `{"name": "..."}`, trimmed, 2 to 40 characters on one line with a
letter (app/users.py `clean_name`, the bot's /name uses the same), else 400
`bad_name`; one of the two keys per request, anything else is 400 `bad_request`.
The language is one setting per person: the bot reads the same
`users.lang`, so a language picked on the dashboard is the bot's too, and
when the bot is on the person's chat menu follows it (as after a choice in
the bot). Both answers also carry `api_tokens`: how many of the person's api
tokens still work (TT-32), so the dashboard can say "you already have 2", and
`kit_latest` (TT-58): the kit version the server hands out today, the same
number every response's `X-Team-Tasks-Kit` header says (`tasks me` compares it
with its own).

TT-67: the notifications, one setting in two places (the bot's `/notify_settings` and
the site's gear): `PATCH {"notify_mode": "mine" | "all" | "off"}` (who: the same
`users.notify_mode` the bot writes) and `PATCH {"notify_outlets": "telegram" | "teams" |
"both"}` (where; `teams` / `both` only with a live Teams chat, else 400 `bad_request`:
connect Teams first). `GET` adds `notify_outlets` and `teams: {available, linked}`:
available = Teams is configured on this server, linked = the person's Teams chat is
connected and not blocked (always false while Teams is not available). A bearer changes
its own person's, like the language and the name. Silent: no event, no notification.

TT-102: every answer also carries `microsoft: {available, email}`: available = the
Microsoft sign-in is on (the four MS_* variables), email = the work account connected to
the person (null when none, and always null while it is off).

`POST /api/me/api-token` (TT-32) is the website's door to the bot's `/token`:
it mints a personal api token for the signed-in person, hashed at rest and
shown once, and answers `{token, created_at}`. Session only: a bearer must not
mint another bearer (403 `session_required`). Earlier tokens stay valid, as
with `/token`. At most `WEB_TOKENS_PER_HOUR` an hour per person, counted
together with the tokens the website's agent kit carries (TT-41: one ceiling
for the website's two ways to a key; 429 `too_many_requests`). No event, no
notification. Since TT-41 the dashboard no longer calls it (the kit carries
the key); the CLI and a future kit refresh may.
"""

from __future__ import annotations

import logging
import sqlite3
from typing import Annotated, Any

from fastapi import APIRouter, BackgroundTasks, Body, Request, Response

from app.auth import CurrentUser, SessionUser, count_live_api_tokens, create_api_token_limited
from app.bot.access import set_notify_mode
from app.bot.client import BotApi
from app.bot.i18n import LANGS, bot_commands
from app.bot.kit import KIT_TOKEN_LABEL, KIT_VERSION
from app.bot.language import user_lang
from app.config import Settings
from app.deps import Conn, SettingsDep, no_params
from app.errors import bad_request
from app.microsoft import link_of_user
from app.teams import teams_available
from app.teams.links import is_linked
from app.users import (
    NAME_RULE,
    NOTIFY_MODES,
    NOTIFY_OUTLETS,
    User,
    clean_name,
    get_user,
    set_name,
    set_notify_outlets,
)

log = logging.getLogger(__name__)

router = APIRouter(prefix="/api")

JsonObject = Annotated[dict[str, Any], Body()]

# The label of the tokens this endpoint mints (the bot's `/token` uses "telegram"
# or the person's own words). The hourly ceiling is the website's: it counts this
# label and the kit's together (TT-41), so a session gets at most five new keys
# an hour whichever of the two ways it asks.
WEB_TOKEN_LABEL = "website"
WEB_TOKENS_PER_HOUR = 5
WEB_CEILING_LABELS = (WEB_TOKEN_LABEL, KIT_TOKEN_LABEL)


def me_json(conn: sqlite3.Connection, user: User) -> dict[str, Any]:
    # These are the caller's own settings; other users' are never exposed.
    available = teams_available()
    return {
        **user.public(),
        "notify_mode": user.notify_mode,
        # TT-67: where the notifications go, and whether Teams is there to choose
        "notify_outlets": user.notify_outlets,
        "teams": {"available": available, "linked": available and is_linked(conn, user.id)},
        "lang": user.lang,
        "effective_lang": user_lang(user),
        "api_tokens": count_live_api_tokens(conn, user.id),
        "kit_latest": KIT_VERSION,
    }


def microsoft_json(conn: sqlite3.Connection, settings: Settings, user_id: int) -> dict[str, Any]:
    """TT-102: `{available, email}` for the person (see the module's docstring)."""
    link = link_of_user(conn, user_id) if settings.microsoft_on else None
    return {"available": settings.microsoft_on, "email": link.email if link else None}


@router.get("/me")
def me(request: Request, user: CurrentUser, conn: Conn, settings: SettingsDep) -> dict[str, Any]:
    no_params(request)
    return {**me_json(conn, user), "microsoft": microsoft_json(conn, settings, user.id)}


@router.post("/me/api-token", status_code=201)
def mint_api_token(user: SessionUser, conn: Conn, response: Response) -> dict[str, str]:
    token, created_at = create_api_token_limited(
        conn, user.id, WEB_TOKEN_LABEL, WEB_TOKENS_PER_HOUR, WEB_CEILING_LABELS
    )
    response.headers["cache-control"] = "no-store"  # the token is shown once, never cached
    log.info("user #%d created an api token on the website", user.id)
    return {"token": token, "created_at": created_at}


async def set_chat_menu(api: BotApi, chat_id: int, lang: str) -> None:
    """The person's own "/" menu in the bot, in their language; a failure is logged."""
    try:
        await api.set_my_commands(bot_commands(lang), scope={"type": "chat", "chat_id": chat_id})
    except Exception as exc:
        log.warning("could not set a chat's command menu: %s", type(exc).__name__)


@router.patch("/me")
def patch_me(
    user: CurrentUser,
    conn: Conn,
    body: JsonObject,
    request: Request,
    background: BackgroundTasks,
    settings: SettingsDep,
) -> dict[str, Any]:
    answer = _patch_me(user, conn, body, request, background)
    return {**answer, "microsoft": microsoft_json(conn, settings, user.id)}


def _patch_me(
    user: User,
    conn: sqlite3.Connection,
    body: dict[str, Any],
    request: Request,
    background: BackgroundTasks,
) -> dict[str, Any]:
    if set(body) == {"name"}:
        return _rename(conn, user, body["name"])
    if set(body) == {"notify_mode"}:
        return _notify_mode(conn, user, body["notify_mode"])
    if set(body) == {"notify_outlets"}:
        return _notify_outlets(conn, user, body["notify_outlets"])
    if set(body) != {"lang"}:
        raise bad_request(
            "bad_request",
            'the body must be one of {"lang": "en" | "uk" | "ru"}, {"name": "..."}, '
            '{"notify_mode": "mine" | "all" | "off"}, '
            '{"notify_outlets": "telegram" | "teams" | "both"}',
        )
    lang = body["lang"]
    if not isinstance(lang, str) or lang not in LANGS:
        raise bad_request("bad_request", "lang must be one of: " + ", ".join(LANGS))
    with conn:
        conn.execute("UPDATE users SET lang = ? WHERE id = ?", (lang, user.id))
    api: BotApi | None = getattr(request.app.state, "bot_api", None)
    if api is not None and user.telegram_id is not None and lang != user.lang:
        background.add_task(set_chat_menu, api, user.telegram_id, lang)
    return me_json(conn, get_user(conn, user.id) or user)


def _notify_mode(conn: sqlite3.Connection, user: User, value: object) -> dict[str, Any]:
    """TT-67: who the person hears about, the bot's `/notify_settings` mode (one setting)."""
    if not isinstance(value, str) or value not in NOTIFY_MODES:
        raise bad_request("bad_request", "notify_mode must be one of: " + ", ".join(NOTIFY_MODES))
    if value != user.notify_mode:
        set_notify_mode(conn, user.id, value)
        log.info("user #%d set their notification mode to %s", user.id, value)
    return me_json(conn, get_user(conn, user.id) or user)


def _notify_outlets(conn: sqlite3.Connection, user: User, value: object) -> dict[str, Any]:
    """TT-67: where the person's notifications go; Teams only with a live Teams chat."""
    if not isinstance(value, str) or value not in NOTIFY_OUTLETS:
        raise bad_request(
            "bad_request", "notify_outlets must be one of: " + ", ".join(NOTIFY_OUTLETS)
        )
    if value != "telegram" and not (teams_available() and is_linked(conn, user.id)):
        raise bad_request(
            "bad_request",
            f"notify_outlets {value!r} needs a connected Teams chat: connect Teams first",
        )
    if value != user.notify_outlets:
        set_notify_outlets(conn, user.id, value)
        log.info("user #%d set where their notifications go: %s", user.id, value)
    return me_json(conn, get_user(conn, user.id) or user)


def _rename(conn: sqlite3.Connection, user: User, value: object) -> dict[str, Any]:
    """TT-52: the caller's own name (a bearer renames the person it belongs to, nobody
    else: the body names no one)."""
    name = clean_name(value)
    if name is None:
        raise bad_request("bad_name", f"name: {NAME_RULE}")
    if name != user.name:
        set_name(conn, user.id, name)
        log.info("user #%d changed their name", user.id)
    return me_json(conn, get_user(conn, user.id) or user)
