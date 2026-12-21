"""Tiny server-rendered HTML pages for the login-link flow.

People open login links from Telegram in a browser, so these answers are HTML,
not JSON (docs/API.md, "Rules every client relies on"). One inline script on
the Continue page (TT-33: the used link leaves the history), inline CSS,
UTF-8, in the language of the person the link belongs to (TT-24; the texts are
`page.*` in app/bot/i18n/, English by default). Every page is `no-store` and
sends no referrer, because the URL carries a sign-in token.

The look is the dashboard's Questera world (TT-07 Arm A): a slim dark bar
with the Q mark and the app's name (APP_NAME), one centred card, one primary button
in the calm accent (TT-23: an orange outline and orange text on the dark
surface; the gradient stays on the Q mark only). Colours exist only as copies of the design tokens
(`_work/design/kit/tokens.css`, the dashboard's `app/static/tokens.css` once
it lands) in the `:root` block; tests/test_auth.py checks that every copy
matches its token and that no raw colour appears anywhere else. Nothing is
fetched: the mark is inline SVG, the fonts are the system stack.
"""

from __future__ import annotations

import base64
import hashlib
from html import escape

from fastapi.responses import HTMLResponse

from app import instance
from app.bot.i18n import DEFAULT_LANG, normalize_lang, t
from app.config import SESSION_TTL_DAYS

# TT-33 (UX round 2, F1): Continue signs in without leaving the sign-in link in
# the browser's history. The POST goes by fetch and the page REPLACES itself
# with the dashboard (`location.replace`), so Back from the dashboard never
# lands on the sign-in page again. A refused link (410 / 403)
# replaces the page with the same URL, whose GET says why; without script, or
# when the request fails on the way, the form posts as before (a 303).
# TT-61: the 303 goes to the link's destination (a task link opened before
# signing in), so the page replaces itself with where the fetch landed, the
# path and query only and only on this origin, else `/`.
# The only script the pages carry, inline, pinned by its hash in the CSP.
CONTINUE_SCRIPT = """(function () {
  var form = document.querySelector('form');
  if (!form || !window.fetch) return;
  form.addEventListener('submit', function (event) {
    event.preventDefault();
    var button = form.querySelector('button');
    if (button) button.disabled = true;
    fetch(window.location.href, { method: 'POST', credentials: 'same-origin' })
      .then(function (response) {
        var next = '/';
        if (response.redirected) {
          var landed = new URL(response.url);
          if (landed.origin === window.location.origin) next = landed.pathname + landed.search;
        }
        window.location.replace(response.ok ? next : window.location.href);
      })
      .catch(function () {
        form.submit();
      });
  });
})();"""
CONTINUE_SCRIPT_HASH = base64.b64encode(hashlib.sha256(CONTINUE_SCRIPT.encode()).digest()).decode()

_HEADERS = {
    "Cache-Control": "no-store",
    "Referrer-Policy": "no-referrer",
    "Content-Security-Policy": (
        "default-src 'none'; style-src 'unsafe-inline'; "
        f"script-src 'sha256-{CONTINUE_SCRIPT_HASH}'; connect-src 'self'; "
        "form-action 'self'; frame-ancestors 'none'"
    ),
}

# The Q mark of `_work/design/kit/assets/questera-q.svg`, its gradient stops
# painted from the brand tokens instead of raw colours.
_Q_MARK = (
    '<svg viewBox="0 0 29 29" role="img" aria-label="{app}">'
    '<path fill-rule="evenodd" clip-rule="evenodd" fill="url(#tt-q)" d="M7.90798 8.27429L6.21335 '
    "9.97505V15.7603L2.59078 12.1378L1.13281 10.6736V7.72762L5.73251 3.11133H18.0085L22.5452 "
    "7.68208V17.9079L17.0782 12.4409V10.1417L15.2211 8.27429H7.90798ZM17.0781 15.1006V22.8238L"
    "20.1438 25.8894H27.867L17.0781 15.1006ZM17.3217 25.727L12.3215 20.7269L8.51983 20.7268L"
    '1.13281 13.3398V21.2735L5.73251 25.8898H17.4771L17.3217 25.727Z"/>'
    '<defs><linearGradient id="tt-q" x1="1.0253" y1="12.6785" x2="151.633" y2="12.6785" '
    'gradientUnits="userSpaceOnUse"><stop class="q-from"/><stop class="q-to" offset="1"/>'
    "</linearGradient></defs></svg>"
)

_TEMPLATE = """<!doctype html>
<html lang="{lang}">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex">
<title>{title} · {app}</title>
<style>
:root {{
  --bar: #0B0D10;
  --canvas: #121417;
  --surface: #1B1E23;
  --hairline-strong: #3D434D;
  --text: #F2F4F7;
  --text-2: #B7BDC7;
  --brand-from: #FF3D00;
  --brand-to: #FF7A00;
  --link: #FF7A00;
  --brand-soft: rgba(255, 90, 0, 0.14);
  --focus: #F2F4F7;
  --font: "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif;
}}
* {{ box-sizing: border-box; }}
body {{ margin: 0; min-height: 100vh; display: flex; flex-direction: column;
       background: var(--canvas); color: var(--text); font: 14px/1.5 var(--font); }}
header {{ display: flex; align-items: center; gap: 12px; height: 52px; padding: 0 24px;
         background: var(--bar); border-bottom: 1px solid var(--hairline-strong);
         font-size: 15px; font-weight: 600; white-space: nowrap; }}
header svg {{ display: block; width: 28px; height: 28px; }}
.q-from {{ stop-color: var(--brand-from); }}
.q-to {{ stop-color: var(--brand-to); }}
main {{ flex: 1; display: flex; align-items: center; justify-content: center;
       padding: 40px 16px; }}
.card {{ width: 100%; max-width: 400px; padding: 32px 24px; text-align: center;
        background: var(--surface); border: 1px solid var(--hairline-strong);
        border-radius: 8px; }}
h1 {{ margin: 0 0 12px; font-size: 18px; font-weight: 600; line-height: 1.25; }}
p {{ margin: 0 0 24px; color: var(--text-2); }}
form {{ margin: 0; }}
.button {{ display: inline-flex; align-items: center; height: 40px; padding: 0 24px;
          border: 1px solid var(--link); border-radius: 8px; background: var(--surface);
          color: var(--link); font: inherit; font-weight: 600;
          text-decoration: none; cursor: pointer; }}
.button:hover {{ background: var(--brand-soft); }}
.button:focus-visible {{ outline: 2px solid var(--focus); outline-offset: 2px; }}
</style>
</head>
<body>
<header>{mark}<span>{app}</span></header>
<main>
<div class="card">
<h1>{title}</h1>
{body}
</div>
</main>
</body>
</html>
"""


def _page(title: str, body: str, status: int, lang: str) -> HTMLResponse:
    app = escape(instance.app_name())
    mark = _Q_MARK.replace("{app}", app)
    html = _TEMPLATE.format(title=escape(title), body=body, mark=mark, lang=lang, app=app)
    return HTMLResponse(html, status_code=status, headers=_HEADERS)


def _paragraph(lang: str, key: str, **values: object) -> str:
    return f"<p>{escape(t(lang, key, **values))}</p>\n"


def login_confirm_page(lang: str = DEFAULT_LANG) -> HTMLResponse:
    """200: one sentence and a Sign in button that POSTs to the same URL."""
    lang = normalize_lang(lang)
    button = escape(t(lang, "page.continue"))
    body = _paragraph(
        lang, "page.sign_in.text", button=t(lang, "page.continue"), days=SESSION_TTL_DAYS
    ) + (
        f'<form method="post"><button class="button" type="submit">{button}</button></form>\n'
        f"<script>{CONTINUE_SCRIPT}</script>"
    )
    return _page(t(lang, "page.sign_in.title"), body, 200, lang)


def bot_login_url(bot_username: str, payload: str = "login") -> str:
    """The deep link that opens the bot and asks it for a fresh sign-in link.

    `payload` (TT-61): `login_<code>` when the link carries a destination
    (app/login_intents.py), so the link the bot mints lands there. No name known
    (BOT_USERNAME empty and getMe not answered): "", no link at all.
    """
    return f"https://t.me/{bot_username}?start={payload}" if bot_username else ""


def _bot_button(bot_url: str, label: str, lang: str) -> str:
    """The button back to the bot; without a link, the sentence that the bot is not
    connected yet (never a dead `https://t.me/?start=` link)."""
    if not bot_url:
        return _paragraph(lang, "page.no_bot")
    return f'<a class="button" href="{escape(bot_url)}">{escape(label)}</a>'


def link_expired_page(bot_url: str, lang: str = DEFAULT_LANG) -> HTMLResponse:
    """410 for an expired or unknown link, on GET and on POST; a button back to the bot,
    and the sentence that points at it only when there is one."""
    lang = normalize_lang(lang)
    press = _paragraph(lang, "page.expired.press") if bot_url else ""
    body = (
        _paragraph(lang, "page.expired.text")
        + press
        + _bot_button(bot_url, t(lang, "page.expired.button"), lang)
    )
    return _page(t(lang, "page.expired.title"), body, 410, lang)


def not_approved_page(bot_url: str, lang: str = DEFAULT_LANG) -> HTMLResponse:
    """403 for a link whose user is pending or disabled; a button back to the bot."""
    lang = normalize_lang(lang)
    body = _paragraph(lang, "page.not_approved.text") + _bot_button(
        bot_url, t(lang, "page.not_approved.button"), lang
    )
    return _page(t(lang, "page.not_approved.title"), body, 403, lang)


# TT-102: the Microsoft sign-in's answers. Each says why and has one button back to the
# dashboard's sign-in card (`/`, with the place the person was going to when there is one).
MICROSOFT_PAGES: dict[str, tuple[str, int]] = {
    "failed": ("page.ms.failed.title", 400),  # no flow, a replayed one, a refused code
    "domain": ("page.ms.domain.title", 403),  # an email outside MS_ALLOWED_DOMAINS
    "taken": ("page.ms.taken.title", 409),  # the signed-in person has another account
    "waiting": ("page.not_approved.title", 403),  # pending: the admins were told
}


def microsoft_page(kind: str, back: str = "/", lang: str = DEFAULT_LANG) -> HTMLResponse:
    """One of MICROSOFT_PAGES in the person's language; `back` a dashboard address."""
    lang = normalize_lang(lang)
    title_key, status = MICROSOFT_PAGES[kind]
    body = _paragraph(lang, f"page.ms.{kind}.text") + _bot_button(
        back, t(lang, "page.ms.back"), lang
    )
    return _page(t(lang, title_key), body, status, lang)
