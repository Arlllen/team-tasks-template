"""Sign in with Microsoft (TT-102): OpenID Connect against one Entra tenant.

The flow (app/microsoft_routes.py is the HTTP side): authorization code + PKCE, a
confidential client (the client secret goes to the token endpoint only, never to the
browser, a page or a log line). `GET /auth/microsoft` keeps state, nonce, the PKCE
verifier and the destination in a short-lived cookie signed with SECRET_KEY
(`flow_cookie` / `read_flow`); the callback checks the state against it, trades the code
for an id_token and checks its claims (`check_claims`). A flow is single use: the
callback forgets the cookie and remembers its state until the cookie would have expired
(`spend_state`, this process's memory: one process serves the app).

The person behind an account is the (tenant, `oid`) pair in `microsoft_links`, one row
per person and one person per account. Which outcome a sign-in has is `resolve`'s.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import sqlite3
import threading
import time
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlencode

import httpx

from app.config import Settings
from app.db import now_iso
from app.users import NAME_MAX, User, clean_name, get_user

AUTHORITY = "https://login.microsoftonline.com"
SCOPE = "openid profile email"
FLOW_COOKIE = "tt_ms_flow"
FLOW_PATH = "/auth/microsoft"
FLOW_TTL_SECONDS = 600
CLOCK_SKEW_SECONDS = 300
TOKEN_TIMEOUT_SECONDS = 10.0
_SPENT_MAX = 10_000  # states remembered at once; past it the oldest go first


def issuer(settings: Settings) -> str:
    return f"{AUTHORITY}/{settings.ms_tenant_id}/v2.0"


def redirect_uri(settings: Settings) -> str:
    return f"{settings.public_url}/auth/microsoft/callback"


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


# --- the flow cookie ---------------------------------------------------------------------


@dataclass(frozen=True)
class Flow:
    """One sign-in in flight: what the callback checks and where it lands."""

    state: str
    nonce: str
    verifier: str
    next: str | None
    expires: int  # unix seconds
    # The sha256 of the session cookie the start was made under (`hash_token`), else None:
    # only that same session may have the account linked to it (`resolve`'s outcome 2).
    session: str | None = None

    @property
    def challenge(self) -> str:
        """The PKCE S256 challenge of the verifier."""
        return _b64(hashlib.sha256(self.verifier.encode("ascii")).digest())


def new_flow(next_path: str | None, now: float | None = None, session: str | None = None) -> Flow:
    moment = int(time.time() if now is None else now)
    return Flow(
        state=secrets.token_urlsafe(32),
        nonce=secrets.token_urlsafe(32),
        verifier=secrets.token_urlsafe(48),
        next=next_path,
        expires=moment + FLOW_TTL_SECONDS,
        session=session,
    )


def _signature(settings: Settings, body: str) -> str:
    key = f"tt-102 microsoft flow\n{settings.secret_key}".encode()
    return _b64(hmac.new(key, body.encode("ascii"), hashlib.sha256).digest())


def flow_cookie(settings: Settings, flow: Flow) -> str:
    payload = {
        "s": flow.state,
        "n": flow.nonce,
        "v": flow.verifier,
        "x": flow.next,
        "e": flow.expires,
        "u": flow.session,
    }
    body = _b64(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    return f"{body}.{_signature(settings, body)}"


def read_flow(settings: Settings, value: str | None, now: float | None = None) -> Flow | None:
    """The flow the cookie carries; None when it is missing, forged, broken or expired."""
    if not value or not value.isascii() or value.count(".") != 1:
        return None
    body, signature = value.split(".")
    if not hmac.compare_digest(
        signature.encode("ascii", "replace"), _signature(settings, body).encode()
    ):
        return None
    try:
        data = json.loads(_unb64(body))
    except (ValueError, UnicodeDecodeError):
        return None
    if not isinstance(data, dict):
        return None
    state, nonce, verifier, target, expires = (data.get(k) for k in ("s", "n", "v", "x", "e"))
    if not all(isinstance(v, str) and v for v in (state, nonce, verifier)):
        return None
    if not isinstance(expires, int) or expires <= (time.time() if now is None else now):
        return None
    session = data.get("u")
    return Flow(
        str(state),
        str(nonce),
        str(verifier),
        target if isinstance(target, str) else None,
        expires,
        session if isinstance(session, str) else None,
    )


_spent: dict[str, float] = {}
_spent_lock = threading.Lock()


def spend_state(flow: Flow, now: float | None = None) -> bool:
    """Mark the flow's state used; False when it was used already (a replayed cookie)."""
    moment = time.time() if now is None else now
    key = hashlib.sha256(flow.state.encode("ascii")).hexdigest()
    with _spent_lock:
        for old in [k for k, until in _spent.items() if until <= moment]:
            del _spent[old]
        if key in _spent:
            return False
        while len(_spent) >= _SPENT_MAX:
            del _spent[next(iter(_spent))]
        _spent[key] = float(flow.expires)
    return True


def authorize_url(settings: Settings, flow: Flow) -> str:
    query = {
        "client_id": settings.ms_client_id,
        "response_type": "code",
        "redirect_uri": redirect_uri(settings),
        "response_mode": "query",
        "scope": SCOPE,
        "state": flow.state,
        "nonce": flow.nonce,
        "code_challenge": flow.challenge,
        "code_challenge_method": "S256",
        "prompt": "select_account",
    }
    return f"{AUTHORITY}/{settings.ms_tenant_id}/oauth2/v2.0/authorize?{urlencode(query)}"


# --- the code, the id_token, the claims --------------------------------------------------


class SignInError(Exception):
    """The sign-in cannot go on; `reason` is a short code for the log and the tests."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def redeem_code(
    settings: Settings, flow: Flow, code: str, transport: httpx.BaseTransport | None = None
) -> dict[str, Any]:
    """Trade the code for tokens at the tenant's token endpoint; the id_token's claims.

    The client secret goes in the form body of this one request over TLS; an error answer
    is reported by its status and Microsoft's `error` code only (never the body, which
    can echo what was sent)."""
    url = f"{AUTHORITY}/{settings.ms_tenant_id}/oauth2/v2.0/token"
    form = {
        "client_id": settings.ms_client_id,
        "client_secret": settings.ms_client_secret,
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": redirect_uri(settings),
        "code_verifier": flow.verifier,
        "scope": SCOPE,
    }
    try:
        with httpx.Client(transport=transport, timeout=TOKEN_TIMEOUT_SECONDS) as client:
            response = client.post(url, data=form, headers={"Accept": "application/json"})
    except httpx.HTTPError as exc:
        raise SignInError(f"token endpoint unreachable ({type(exc).__name__})") from None
    try:
        data = response.json()
    except ValueError:
        data = None
    if response.status_code != 200 or not isinstance(data, dict):
        error = data.get("error") if isinstance(data, dict) else None
        shown = error if isinstance(error, str) and error.replace("_", "").isalnum() else "-"
        raise SignInError(f"token endpoint {response.status_code} {shown}")
    id_token = data.get("id_token")
    if not isinstance(id_token, str):
        raise SignInError("no id_token")
    return decode_id_token(id_token)


def decode_id_token(id_token: str) -> dict[str, Any]:
    """The payload of a JWT, unverified.

    No signature check, on purpose: this token came straight from the token endpoint over
    TLS, in answer to a request authenticated with the client secret, so its issuer is
    the TLS peer (OpenID Connect Core 1.0, 3.1.3.7, point 6). The claims are still checked
    (`check_claims`). A token from anywhere else (a browser, a header) must never come here.
    """
    parts = id_token.split(".")
    if len(parts) != 3:
        raise SignInError("id_token is not a JWT")
    try:
        claims = json.loads(_unb64(parts[1]))
    except (ValueError, UnicodeDecodeError):
        raise SignInError("id_token payload unreadable") from None
    if not isinstance(claims, dict):
        raise SignInError("id_token payload unreadable")
    return claims


@dataclass(frozen=True)
class Identity:
    """Who signed in: the account's key (tenant, oid), its email and its name."""

    tenant_id: str
    oid: str
    email: str
    name: str


def _number(claims: dict[str, Any], key: str) -> float | None:
    value = claims.get(key)
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value)


def check_claims(
    settings: Settings, claims: dict[str, Any], flow: Flow, now: float | None = None
) -> Identity:
    """The id_token's claims against this server and this flow; the identity, or
    SignInError: `iss` the tenant's v2 issuer, `aud` the client id, `tid` the tenant,
    `nonce` the flow's, `exp` / `nbf` within CLOCK_SKEW_SECONDS, `oid` present."""
    moment = time.time() if now is None else now
    tenant = settings.ms_tenant_id.lower()
    iss = claims.get("iss")
    if not isinstance(iss, str) or iss.lower() != issuer(settings).lower():
        raise SignInError("wrong iss")
    if claims.get("aud") != settings.ms_client_id:
        raise SignInError("wrong aud")
    # A guest (B2B) signs in to our tenant too, with our `tid` and `iss`, but its email
    # comes from its home identity and is not proven: `idp` names that home and differs
    # from `iss`; a member carries no `idp`, or `iss` itself.
    idp = claims.get("idp")
    if idp is not None and (not isinstance(idp, str) or idp.lower() != iss.lower()):
        raise SignInError("guest account")
    tid = claims.get("tid")
    if not isinstance(tid, str) or tid.lower() != tenant:
        raise SignInError("wrong tid")
    nonce = claims.get("nonce")
    if not isinstance(nonce, str) or not hmac.compare_digest(nonce.encode(), flow.nonce.encode()):
        raise SignInError("wrong nonce")
    exp = _number(claims, "exp")
    if exp is None or exp + CLOCK_SKEW_SECONDS <= moment:
        raise SignInError("expired")
    nbf = _number(claims, "nbf")
    if nbf is not None and nbf - CLOCK_SKEW_SECONDS > moment:
        raise SignInError("not yet valid")
    oid = claims.get("oid")
    if not isinstance(oid, str) or not oid.strip():
        raise SignInError("no oid")
    raw_email = claims.get("email")
    if not isinstance(raw_email, str) or "@" not in raw_email:
        raw_email = claims.get("preferred_username")
    email = raw_email.strip().lower() if isinstance(raw_email, str) else ""
    if email.count("@") != 1 or not email.split("@")[0]:
        raise SignInError("no email")
    raw_name = claims.get("name")
    # The name rule every door keeps (app/users.py `clean_name`), else the email's local part.
    joined = " ".join(raw_name.split())[:NAME_MAX] if isinstance(raw_name, str) else ""
    name = clean_name(joined) or clean_name(email.split("@")[0]) or "Microsoft user"
    return Identity(tid.lower(), oid.strip().lower(), email, name)


def domain_allowed(settings: Settings, email: str) -> bool:
    return email.rsplit("@", 1)[-1].lower() in settings.ms_allowed_domains


# --- the links ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Link:
    user_id: int
    tenant_id: str
    oid: str
    email: str


def _link(row: sqlite3.Row | None) -> Link | None:
    if row is None:
        return None
    return Link(int(row["user_id"]), row["tenant_id"], row["oid"], row["email"])


def link_of_account(conn: sqlite3.Connection, tenant_id: str, oid: str) -> Link | None:
    return _link(
        conn.execute(
            "SELECT * FROM microsoft_links WHERE tenant_id = ? AND oid = ?", (tenant_id, oid)
        ).fetchone()
    )


def link_of_user(conn: sqlite3.Connection, user_id: int) -> Link | None:
    return _link(
        conn.execute("SELECT * FROM microsoft_links WHERE user_id = ?", (user_id,)).fetchone()
    )


def link_by_email(conn: sqlite3.Connection, email: str) -> Link | None:
    """The account whose last sign-in carried this email (any case); the newest link when
    two did (an email can move between accounts)."""
    return _link(
        conn.execute(
            "SELECT * FROM microsoft_links WHERE email = ? ORDER BY linked_at DESC, user_id DESC "
            "LIMIT 1",
            (email.strip().lower(),),
        ).fetchone()
    )


@dataclass(frozen=True)
class Outcome:
    """What a sign-in came to. `kind`: `in` (a session for `user`), `pending` (waiting for
    an admin; `new` the first time, when the admins are told), `disabled`, `taken` (the
    signed-in person already has another Microsoft account)."""

    kind: str
    user: User | None = None
    new: bool = False


def resolve(conn: sqlite3.Connection, identity: Identity, signed_in: User | None) -> Outcome:
    """The account's person, linking or creating one when there is none.

    Linked: that person (active `in`, pending `pending`, disabled `disabled`); the stored
    email follows the sign-in. Not linked, and the browser holds an active session: the
    account is linked to that person (`taken` when they already have another one). Not
    linked, no session: a `pending` member is made with the claim's name and linked, `new`.
    One `BEGIN IMMEDIATE` transaction, so two callbacks of the same account make one row.
    """
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        link = link_of_account(conn, identity.tenant_id, identity.oid)
        new = False
        if link is not None:
            if link.email != identity.email:
                conn.execute(
                    "UPDATE microsoft_links SET email = ? WHERE user_id = ?",
                    (identity.email, link.user_id),
                )
            user_id = link.user_id
        elif signed_in is not None and signed_in.is_active:
            if link_of_user(conn, signed_in.id) is not None:
                return Outcome("taken", signed_in)
            _insert_link(conn, signed_in.id, identity)
            user_id = signed_in.id
        else:
            cur = conn.execute(
                "INSERT INTO users (name, role, state, created_at) "
                "VALUES (?, 'member', 'pending', ?)",
                (identity.name, now_iso()),
            )
            assert cur.lastrowid is not None
            user_id = int(cur.lastrowid)
            _insert_link(conn, user_id, identity)
            new = True
        user = get_user(conn, user_id)
    if user is None:  # a link always names a row; a broken DB answers as refused
        return Outcome("disabled")
    if user.is_active:
        return Outcome("in", user)
    return Outcome("pending" if user.state == "pending" else "disabled", user, new)


def _insert_link(conn: sqlite3.Connection, user_id: int, identity: Identity) -> None:
    conn.execute(
        "INSERT INTO microsoft_links (user_id, tenant_id, oid, email, linked_at) "
        "VALUES (?, ?, ?, ?, ?)",
        (user_id, identity.tenant_id, identity.oid, identity.email, now_iso()),
    )
