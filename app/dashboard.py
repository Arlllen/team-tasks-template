"""Serving the dashboard (TT-02): `app/static/` with explicit types and cache headers.

`/` serves `index.html` whatever the session: the page asks `GET /api/me` and
shows the login card on 401, so there is no separate login route. Types are
pinned per extension instead of trusting `mimetypes` (on Windows the registry
can map `.js` to `text/plain`, and browsers refuse ES modules served that way).

Caching: the vendored Vue build is referenced with its version in the query
(`/vendor/vue.global.prod.js?v=3.5.34`) and never changes in place, so
`vendor/` is cached for a year; everything else is `no-cache` (the browser
revalidates with the ETag and gets a 304), so a deploy reaches the team on
the next page load.

Content-Security-Policy (TT-23): every file of the page, the page itself
included, carries `CSP` below, so the browser itself refuses anything the
page does not serve (no CDN, no external fetch, no framing). Vue's runtime
template compiler needs `'unsafe-eval'`; if the page ever switches to
pre-compiled render functions, drop it. A 304 carries it too. `blob:` in
img-src (TT-20b): the comment box's previews of files not sent yet (object URLs).

`index.html` is rendered per request (TT-103): its `%APP_NAME%` and `%BOT_USERNAME%`
marks become the instance's words (app/instance.py), so the tab, the bar and the
sign-in button name this instance; its ETag is the rendered bytes' hash.
"""

from __future__ import annotations

import hashlib
import os
from html import escape
from pathlib import Path

from starlette._utils import get_route_path
from starlette.datastructures import Headers
from starlette.responses import FileResponse, Response
from starlette.staticfiles import NotModifiedResponse, PathLike, StaticFiles
from starlette.types import Scope

from app import instance

STATIC_DIR = Path(__file__).resolve().parent / "static"

# Starlette appends "; charset=utf-8" to text/* types itself.
MEDIA_TYPES: dict[str, str] = {
    ".html": "text/html",
    ".js": "text/javascript",
    ".mjs": "text/javascript",
    ".css": "text/css",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".ico": "image/x-icon",
    ".json": "application/json",
}

CACHE_IMMUTABLE = "public, max-age=31536000, immutable"
CACHE_REVALIDATE = "no-cache"

CSP = (
    "default-src 'self'; script-src 'self' 'unsafe-eval'; style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data: blob:; connect-src 'self'; frame-ancestors 'none'"
)


def cache_control(route_path: str) -> str:
    """The Cache-Control value for a path under the static mount."""
    return CACHE_IMMUTABLE if route_path.startswith("/vendor/") else CACHE_REVALIDATE


INDEX = STATIC_DIR / "index.html"


def render_index(template: str) -> str:
    """index.html with the instance's app name and bot username in place of the marks."""
    return template.replace("%APP_NAME%", escape(instance.app_name())).replace(
        "%BOT_USERNAME%", escape(instance.bot_username())
    )


class DashboardFiles(StaticFiles):
    """StaticFiles with pinned media types, the cache policy and the CSP above."""

    def file_response(
        self,
        full_path: PathLike,
        stat_result: os.stat_result,
        scope: Scope,
        status_code: int = 200,
    ) -> Response:
        if Path(full_path).resolve() == INDEX:
            return self._index_response(scope, status_code)
        media_type = MEDIA_TYPES.get(Path(full_path).suffix.lower())
        response = FileResponse(
            full_path, status_code=status_code, stat_result=stat_result, media_type=media_type
        )
        response.headers["Cache-Control"] = cache_control(get_route_path(scope))
        response.headers["Content-Security-Policy"] = CSP
        if self.is_not_modified(response.headers, Headers(scope=scope)):
            not_modified = NotModifiedResponse(response.headers)
            not_modified.headers["Content-Security-Policy"] = CSP
            return not_modified
        return response

    def _index_response(self, scope: Scope, status_code: int) -> Response:
        body = render_index(INDEX.read_text(encoding="utf-8")).encode("utf-8")
        etag = f'"{hashlib.sha256(body).hexdigest()[:32]}"'
        headers = {
            "Cache-Control": CACHE_REVALIDATE,
            "Content-Security-Policy": CSP,
            "ETag": etag,
        }
        if etag in Headers(scope=scope).get("if-none-match", ""):
            return Response(status_code=304, headers=headers)
        return Response(body, status_code=status_code, media_type="text/html", headers=headers)


def dashboard_files() -> DashboardFiles:
    return DashboardFiles(directory=STATIC_DIR, html=True)
