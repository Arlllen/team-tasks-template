"""Files (TT-20a): the upload, the file itself, the delete, the admin's storage numbers.

- `POST /api/tasks/{id}/attachments`: multipart, the field `files` 1-10 times; 201
  `{attachments: [Attachment]}` (a file the task already holds: `existing: true`).
- `GET /files/{id}`: the bytes, for any active person (session or bearer); 404 for a
  bad id, a deleted file, a gone task or bytes missing on this volume. The type read
  from the bytes at the upload; a bearer (every kit) gets every file as stored; for the
  website's session images inline, an HTML page the tracker's page around it (`frame=1`:
  the bytes for its frame), everything else as a download (`download=1`: any file); the
  headers keep a file from ever acting as the viewer on the team's origin.
- `DELETE /api/attachments/{id}`: 204, anyone active (the trash keeps it 30 days).
- `GET /api/admin/storage`: the volume and what fills it (admins).

The upload never declares `UploadFile` / `Form` parameters: FastAPI would read the
whole body before `CurrentUser` answers 401. The route takes the `Request`, lets the
dependency refuse an anonymous caller first, refuses a `Content-Length` over 32 MiB at
once, and only then parses the form through a `receive` that counts the body (a chunked
body has no length). Every disk and SQLite step runs in the threadpool: the event loop
serves the webhook, the MCP door and every other request meanwhile.
"""

from __future__ import annotations

import contextlib
import html
import re
import sqlite3
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

from fastapi import APIRouter, Request, Response
from fastapi.responses import FileResponse, JSONResponse
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import UploadFile
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.requests import ClientDisconnect
from starlette.types import Message

from app.api.tasks import IdempotencyKey, parse_task_id, write_response
from app.attachments import (
    IMAGE_TYPES,
    FileBatch,
    Incoming,
    add_comment_with_files,
    add_task_files,
    ascii_name,
    delete_attachment,
    file_path,
    live_file,
    storage_report,
)
from app.auth import AdminUser, CurrentUser, SeenBoards, by_bearer
from app.boards import Seen
from app.config import REQUEST_MAX_BYTES, REQUEST_MAX_FILES, Settings
from app.db import MAX_ROW_ID
from app.deps import Conn, DispatcherDep, SettingsDep, no_params
from app.errors import ApiError, bad_request, not_found
from app.tasks import require_task
from app.users import User
from app.writes import Dispatcher, check_fields, check_params, parse_idempotency_key

router = APIRouter()

# The headers of a served file (docs/API.md, Files): a browser may keep it a day, never a
# shared cache; the stored type only (no sniffing); nothing in it runs, even opened as
# a page of the team's origin; no other site embeds it.
FILE_HEADERS: dict[str, str] = {
    "Cache-Control": "private, max-age=86400",
    "X-Content-Type-Options": "nosniff",
    "Content-Security-Policy": "default-src 'none'; img-src 'self'; style-src 'unsafe-inline'; "
    "sandbox",
    "Cross-Origin-Resource-Policy": "same-origin",
}
# An HTML file (docs/DECISIONS.md, Files). Its bytes run only under this sandbox: an opaque
# origin (no session, no cookie, no storage of the team's), its own scripts and styles,
# data: / blob: pictures and data: fonts, no fetch, form, popup or base. Never add
# allow-same-origin, -forms, -popups or -top-navigation. A top-level sandboxed page can still
# navigate itself anywhere (a URL can carry what it holds), so the website's session gets the
# bytes only inside the frame of WRAPPER_HTML, whose CSP lets it hold `/files/` and nothing else.
PAGE_CSP = (
    "sandbox allow-scripts; default-src 'none'; script-src 'unsafe-inline'; "
    "style-src 'unsafe-inline'; img-src data: blob:; font-src data:; connect-src 'none'; "
    "form-action 'none'; base-uri 'none'"
)
FRAME_CSP = PAGE_CSP + "; frame-ancestors 'self'"  # `frame=1`: framed by the tracker alone
FRAME_SANDBOX = "allow-scripts"  # the frame's own sandbox attribute
FRAME_DESTS = frozenset({"iframe", "frame"})
PAGE_TYPE = "text/html"
# The tracker's page around an HTML file: nothing of its own runs; never framed itself.
WRAPPER_HTML = (
    '<!DOCTYPE html>\n<html lang="{lang}"><head><meta charset="utf-8">'
    '<meta name="viewport" content="width=device-width, initial-scale=1"><title>{name}</title>'
    "<style>html,body{{margin:0;height:100%}}body{{display:flex;flex-direction:column;"
    "background:#17181c;color:#e6e7ea;font:13px/1.25 system-ui,-apple-system,'Segoe UI',"
    "sans-serif}}header{{flex:none;display:flex;align-items:center;gap:12px;height:36px;"
    "padding:0 12px;border-bottom:1px solid #2b2e35}}header span{{flex:1;min-width:0;"
    "overflow:hidden;text-overflow:ellipsis;white-space:nowrap}}header a{{flex:none;"
    "color:inherit}}iframe{{flex:1;width:100%;border:0;background:#fff}}</style></head>"
    '<body><header><span>{name}</span><a href="/files/{id}?download=1" download="{name}">'
    "{download}</a></header>"
    '<iframe src="/files/{id}?frame=1" sandbox="{sandbox}" referrerpolicy="no-referrer" '
    'title="{name}"></iframe></body></html>\n'
)
DOWNLOAD_WORD = {"en": "Download", "uk": "Завантажити", "ru": "Скачать"}
# A multipart part that is not a file: a comment's text (4000 characters, UTF-8).
FIELD_MAX_BYTES = 64 * 1024
_ID_RE = re.compile(r"[1-9][0-9]{0,18}")


def parse_file_id(raw: str) -> int:
    """A path id that is not an integer SQLite can hold names no file (404)."""
    if _ID_RE.fullmatch(raw) and int(raw) <= MAX_ROW_ID:
        return int(raw)
    raise not_found(f"file {raw[:40]!r}")


def request_too_large() -> ApiError:
    limit = REQUEST_MAX_BYTES // (1024 * 1024)
    return ApiError(
        413,
        "request_too_large",
        f"the request is over {limit} MB: send at most {REQUEST_MAX_FILES} files and "
        f"{limit} MB in one request",
    )


def is_multipart(request: Request) -> bool:
    content_type = request.headers.get("content-type", "")
    return content_type.split(";", 1)[0].strip().lower() == "multipart/form-data"


def _counted(receive: Callable[[], Awaitable[Message]], limit: int) -> Callable[..., Any]:
    """`receive` that refuses a body past `limit` bytes while it arrives (413)."""
    seen = 0

    async def counted() -> Message:
        nonlocal seen
        message = await receive()
        if message["type"] == "http.request":
            seen += len(message.get("body", b""))
            if seen > limit:
                raise request_too_large()
        return message

    return counted


def check_length(request: Request) -> None:
    """A declared body over the cap is refused before a byte of it is read."""
    length = request.headers.get("content-length", "").strip()
    if length.isdigit() and int(length) > REQUEST_MAX_BYTES:
        raise request_too_large()


@dataclass
class Upload:
    """A parsed multipart request: the text field (a comment's `body`), the files."""

    body: str | None
    files: list[Incoming]


@contextlib.asynccontextmanager
async def read_upload(
    request: Request, settings: Settings, *, text_field: str | None = None
) -> AsyncIterator[Upload]:
    """The multipart form, counted while it streams, its files copied onto the volume
    (`.incoming/`) with their hashes and types. On the way out every spooled part and
    every `.incoming` copy a write did not take is removed, whatever happened."""
    if not is_multipart(request):
        raise bad_request("bad_request", "send the files as multipart/form-data, parts `files`")
    check_length(request)
    counted = Request(request.scope, _counted(request.receive, REQUEST_MAX_BYTES))
    batch = FileBatch(settings)
    form = None
    try:
        try:
            form = await counted.form(
                max_files=REQUEST_MAX_FILES, max_fields=3, max_part_size=FIELD_MAX_BYTES
            )
        except StarletteHTTPException as exc:
            detail = str(exc.detail)
            if "Too many files" in detail:
                detail = f"at most {REQUEST_MAX_FILES} files in one request"
            raise bad_request("bad_request", f"multipart: {detail}") from None
        except ClientDisconnect:
            raise bad_request("bad_request", "the upload was cut off") from None
        parts: list[UploadFile] = []
        body: str | None = None
        known = ("files", text_field) if text_field else ("files",)
        for name, value in form.multi_items():
            check_fields({name: value}, known)
            if name == "files":
                if not isinstance(value, UploadFile):
                    raise bad_request("bad_request", "files: send each file as a file part")
                parts.append(value)
            elif body is not None or not isinstance(value, str):
                raise bad_request("bad_request", f"{name}: send it once, as text")
            else:
                body = value
        files = await run_in_threadpool(batch.take, parts)
        yield Upload(body, files)
    finally:
        if form is not None:
            await form.close()
        await run_in_threadpool(batch.cleanup)


@router.post("/api/tasks/{task_id}/attachments", status_code=201)
async def post_attachments(
    request: Request,
    user: CurrentUser,
    seen: SeenBoards,
    conn: Conn,
    settings: SettingsDep,
    dispatcher: DispatcherDep,
    task_id: str,
    idempotency_key: IdempotencyKey = None,
) -> JSONResponse:
    no_params(request)
    tid = parse_task_id(task_id)
    key = parse_idempotency_key(idempotency_key)
    await run_in_threadpool(require_task, conn, tid, seen)  # 404 before the body is read
    async with read_upload(request, settings) as upload:
        result = await run_in_threadpool(
            lambda: add_task_files(
                conn,
                settings,
                user,
                tid,
                upload.files,
                idempotency_key=key,
                dispatcher=dispatcher,
                seen=seen,
            )
        )
    return write_response(result)


async def post_comment_files(
    request: Request,
    user: User,
    conn: sqlite3.Connection,
    settings: Settings,
    dispatcher: Dispatcher,
    task_id: int,
    idempotency_key: str | None,
    seen: Seen,
) -> JSONResponse:
    """A multipart `POST /api/tasks/{id}/comments` (app/api/comments.py): `body` 0-4000
    characters (optional with a file) and `files` 0-10."""
    key = parse_idempotency_key(idempotency_key)
    await run_in_threadpool(require_task, conn, task_id, seen)
    async with read_upload(request, settings, text_field="body") as upload:
        result = await run_in_threadpool(
            lambda: add_comment_with_files(
                conn,
                settings,
                user,
                task_id,
                upload.body,
                upload.files,
                idempotency_key=key,
                dispatcher=dispatcher,
                seen=seen,
            )
        )
    return write_response(result)


def content_disposition(filename: str, inline: bool) -> str:
    """`inline` or `attachment`, an ASCII fallback name and the real one in `filename*`
    (RFC 6266 / 5987), Cyrillic included."""
    kind = "inline" if inline else "attachment"
    return f"{kind}; filename=\"{ascii_name(filename)}\"; filename*=UTF-8''{quote(filename)}"


@dataclass(frozen=True)
class FileAsk:
    download: bool  # `download=1`: any file as a download
    frame: bool  # `frame=1`: an HTML file's bytes for the tracker's frame


_ASK_WORDS = {
    "download": "download takes 1 (the file as a download); leave it out to open it",
    "frame": "frame takes 1 (an HTML file's bytes inside its frame); leave it out to open it",
}


def read_ask(request: Request) -> FileAsk:
    """`download=1` or `frame=1`, never both; another value 400 `bad_param`, another
    parameter 400 `unknown_param`, a repeated one 400 `bad_request`."""
    check_params([name for name, _ in request.query_params.multi_items()], tuple(_ASK_WORDS))
    flags: dict[str, bool] = {}
    for name, words in _ASK_WORDS.items():
        value = request.query_params.get(name)
        if value is not None and value != "1":
            raise bad_request("bad_param", words)
        flags[name] = value is not None
    if flags["download"] and flags["frame"]:
        raise bad_request("bad_param", "download and frame do not go together: ask for one")
    return FileAsk(**flags)


def wrapper_csp(origin: str) -> str:
    """The frame page's CSP: no script, its own style, one frame that may only ever hold a
    file of this server (`origin` as the browser asked: scheme and host)."""
    return (
        f"default-src 'none'; style-src 'unsafe-inline'; frame-src {origin}/files/; "
        "base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
    )


def wrapper_response(request: Request, user: User, row: sqlite3.Row) -> Response:
    """The tracker's page around an HTML file: a bar (its name, Download) over the file in a
    sandboxed frame, in the viewer's language."""
    name = html.escape(str(row["filename"]), quote=True)
    lang = user.lang if user.lang in DOWNLOAD_WORD else "en"
    page = WRAPPER_HTML.format(
        lang=lang, name=name, id=int(row["id"]), download=DOWNLOAD_WORD[lang], sandbox=FRAME_SANDBOX
    )
    origin = f"{request.url.scheme}://{request.url.netloc}"
    headers = {
        "Cache-Control": FILE_HEADERS["Cache-Control"],
        "X-Content-Type-Options": "nosniff",
        "Content-Security-Policy": wrapper_csp(origin),
        "Cross-Origin-Resource-Policy": "same-origin",
        "Referrer-Policy": "no-referrer",
        "Vary": "Sec-Fetch-Dest",
    }
    return Response(page, media_type="text/html", headers=headers)


@router.get("/files/{attachment_id}")
def get_file(
    request: Request,
    user: CurrentUser,
    seen: SeenBoards,
    conn: Conn,
    settings: SettingsDep,
    attachment_id: str,
) -> Response:
    ask = read_ask(request)
    row = live_file(conn, parse_file_id(attachment_id), seen)
    if row is None:
        raise not_found(f"file {attachment_id}")
    path = file_path(settings, int(row["id"]))
    if not path.is_file():
        raise not_found(f"file {attachment_id} (its bytes are not on this server)")
    mime = str(row["mime"])
    if ask.frame and mime != PAGE_TYPE:
        raise bad_request("bad_param", "frame is for an HTML file only; leave it out")
    media_type = f"{mime}; charset=utf-8" if mime.startswith("text/") else mime
    page = mime == PAGE_TYPE and not ask.download and not by_bearer(request)
    inline = page or (mime in IMAGE_TYPES and not ask.download)
    headers = {
        **FILE_HEADERS,
        "Content-Disposition": content_disposition(str(row["filename"]), inline),
    }
    if page:
        # The website's session gets the page around an HTML file; its frame asks `frame=1`
        # and gets the bytes under the sandbox. Only a browser that says it opens `frame=1`
        # as something else than a frame (a crafted link) gets the page around it again.
        dest = request.headers.get("sec-fetch-dest")
        if not ask.frame or (dest is not None and dest not in FRAME_DESTS):
            return wrapper_response(request, user, row)
        headers["Content-Security-Policy"] = FRAME_CSP
        headers["Vary"] = "Sec-Fetch-Dest"
    return FileResponse(path, media_type=media_type, headers=headers)


@router.delete("/api/attachments/{attachment_id}", status_code=204)
def delete_file(
    request: Request, user: CurrentUser, seen: SeenBoards, conn: Conn, attachment_id: str
) -> Response:
    no_params(request)
    delete_attachment(conn, user, parse_file_id(attachment_id), seen)
    return Response(status_code=204)


@router.get("/api/admin/storage")
def admin_storage(request: Request, _admin: AdminUser, settings: SettingsDep) -> dict[str, Any]:
    no_params(request)
    return storage_report(settings)
