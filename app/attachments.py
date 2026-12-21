"""Attachments (TT-20a): screenshots and files on tasks and comments.

The bytes live on the volume once, `DATA_DIR/files/<attachment id>` (no extension, no
user text in any path); the table `attachments` (migration 19) holds the rows. The
rules (docs/API.md "Files"; the owner's rulings of 2026-09-25 ~17:30 in
docs/DECISIONS.md "Attachments"):

- An upload is streamed: the route (app/api/attachments.py) answers 401 before any
  byte is read and counts the body while it arrives (32 MiB, 10 files at most); each
  file is copied into `files/.incoming/<uuid>` with its sha256, its size and its first
  bytes (`FileBatch`), and its type is read from those bytes (`sniff`), never from the
  client: four image types shown inline; pdf, zip, office, video, heic, plain text and
  a web page (html, htm) as downloads, never run; anything else, SVG included, refused.
  A file over 15 MiB is refused (over 5 MiB the clients ask first: the speed bump is
  theirs, not a rule here).
- A write (`add_task_files`, `add_comment_with_files`) is one `BEGIN IMMEDIATE`
  transaction with TT-42's guarantees: the task's 404, the Idempotency-Key over
  `{body, files: [[name, size, sha256]]}` (a replay answers the stored 201 and writes
  nothing), the room made in the file space (`make_room`), the rows, the renames
  `.incoming/<uuid>` -> `files/<id>` (one filesystem: a rename, never a copy), the
  events, the outbox, the answer. So a row always has its bytes; bytes without a row (a
  commit that failed after its rename) are swept.
- The file space rotates (`FILES_QUOTA_MB`, 200 by default): it bounds the bytes of
  every row, live and in the trash. An upload that does not fit evicts the oldest bytes
  first: the trash (the oldest delete first), then live files (the oldest upload
  first), never a file of the request or one it answers with; a live file evicted
  leaves a silent `attachment_removed` event (`reason: evicted`) and a log line. Only
  a request whose own files do not fit the whole space is refused (507
  `storage_full`), and so is one that would leave the volume under 64 MiB free.
- A delete is soft (`delete_attachment`): `deleted_at` set, a silent
  `attachment_removed` event naming who deleted it, the row out of every read and
  count; the bytes stay 30 days (the trash) or until an eviction takes them. A task's
  delete puts its family's files in the trash the same way (app/tasks.py). The sweep
  (`sweep_files`: at startup and after each nightly backup) removes the trash's rows
  and bytes past the 30 days, the bytes no row names and `.incoming` leftovers, both
  older than an hour. The backup image carries every row, the trash's included, so a
  restore on the same volume inside the 30 days brings a deleted file back.
"""

from __future__ import annotations

import base64
import codecs
import hashlib
import io
import logging
import os
import re
import shutil
import sqlite3
import unicodedata
import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, BinaryIO, Protocol

from app import idempotency
from app.boards import Seen, seen_sql
from app.config import (
    FILE_MAX_BYTES,
    FREE_SPACE_FLOOR_BYTES,
    INCOMING_MAX_AGE,
    REQUEST_MAX_FILES,
    TRASH_KEEP,
    Settings,
)
from app.db import connect, to_iso
from app.errors import ApiError, bad_request, not_found
from app.events import close_window, emit, queue_deliveries
from app.users import User
from app.writes import Dispatcher, WriteResult, parse_idempotency_key

log = logging.getLogger(__name__)

CHUNK_BYTES = 64 * 1024
# The first bytes kept for the type (a text file: no NUL in them).
HEAD_BYTES = 8 * 1024
NAME_MAX = 200

# --- the types -------------------------------------------------------------------------

# Shown inline (the dashboard's thumbnails and lightbox); every other type downloads.
IMAGE_TYPES: frozenset[str] = frozenset({"image/png", "image/jpeg", "image/gif", "image/webp"})
# A zip whose name says it is an office file is served as one (a download either way).
OOXML_TYPES: dict[str, str] = {
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
}
# Plain text is taken by its name, and only when it is UTF-8 with no NUL in its head.
TEXT_TYPES: dict[str, str] = {"txt": "text/plain", "csv": "text/csv", "md": "text/markdown"}
# A web page (a self-contained report) is taken by its name too, UTF-8 with no NUL in its
# head, when it begins with markup: a download under the sandbox CSP, never shown.
HTML_EXTS: frozenset[str] = frozenset({"html", "htm"})
# The extension of a file that came without a name (a pasted clipboard image).
EXTENSIONS: dict[str, str] = {
    "image/png": "png",
    "image/jpeg": "jpg",
    "image/gif": "gif",
    "image/webp": "webp",
    "application/pdf": "pdf",
    "application/zip": "zip",
    "video/mp4": "mp4",
    "video/quicktime": "mov",
    "image/heic": "heic",
    **{mime: ext for ext, mime in OOXML_TYPES.items()},
    **{mime: ext for ext, mime in TEXT_TYPES.items()},
    "text/html": "html",
}
# The ISO media brands (the 4 bytes after `ftyp`): a phone's and a screen recorder's
# videos, and the HEIF stills of an iPhone (a download: only Safari draws them).
_MP4_BRANDS = frozenset(
    {b"isom", b"iso2", b"iso4", b"iso5", b"iso6", b"mp41", b"mp42", b"avc1", b"M4V ", b"MSNV"}
)
_MOV_BRANDS = frozenset({b"qt  "})
_HEIF_BRANDS = frozenset({b"heic", b"heix", b"heim", b"heis", b"hevc", b"hevx", b"mif1", b"msf1"})
# A text file that is really markup (an SVG or an HTML page renamed .txt) is refused too.
_MARKUP = re.compile(rb"^(?:\xef\xbb\xbf)?\s*<(?:svg|html|!doctype|\?xml|head|body|script)\b", re.I)
# A web page begins with markup (after a BOM and white space).
_PAGE = re.compile(rb"^(?:\xef\xbb\xbf)?\s*<")


def extension(name: str) -> str:
    """The lower-case extension of a file name, without the dot ('' when none)."""
    stem, dot, ext = name.rpartition(".")
    return ext.lower() if dot and stem and ext else ""


def sniff(head: bytes, name: str, *, utf8: bool = True) -> str | None:
    """The type of a file from its first bytes (`head`, up to HEAD_BYTES); the name
    only tells an office file from a zip and names plain text or a web page (`.html`,
    `.htm`: `text/html` when it begins with `<`). None: not a type the tracker takes
    (the caller refuses it, 400 `bad_file_type`). `utf8`: the whole file decoded as
    UTF-8 (a text file and a page must)."""
    ext = extension(name)
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if head.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if head[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    if len(head) >= 12 and head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "image/webp"
    if head.startswith(b"%PDF-"):
        return "application/pdf"
    if head[:4] in (b"PK\x03\x04", b"PK\x05\x06"):
        return OOXML_TYPES.get(ext, "application/zip")
    if len(head) >= 12 and head[4:8] == b"ftyp":
        brand = head[8:12]
        if brand in _MP4_BRANDS:
            return "video/mp4"
        if brand in _MOV_BRANDS:
            return "video/quicktime"
        if brand in _HEIF_BRANDS:
            return "image/heic"
        return None
    if ext in TEXT_TYPES and utf8 and b"\x00" not in head and not _MARKUP.match(head):
        return TEXT_TYPES[ext]
    if ext in HTML_EXTS and utf8 and b"\x00" not in head and _PAGE.match(head):
        return "text/html"
    return None


# --- the name --------------------------------------------------------------------------

# What a name may not hold (the TT-52 rule of app/users.py): control and invisible
# format characters, separators, lone surrogates; the two joiners are kept.
_NAME_REFUSED = frozenset({"Cc", "Cf", "Cs", "Zl", "Zp"})
_NAME_JOINERS = frozenset({chr(0x200C), chr(0x200D)})
_RESERVED = str.maketrans(dict.fromkeys('<>:"|?*', "_"))


def clean_filename(raw: str | None, mime: str) -> str:
    """The name a file is shown and downloaded under (never a path on the disk): NFC,
    the last segment after `/` or `\\`, no control or invisible character, `< > : " | ?
    *` as `_`, no space or dot at either end, at most 200 characters keeping the
    extension; a name that is only an extension (`.png`) -> `file.png`; nothing left ->
    `file.<the type's extension>`."""
    name = unicodedata.normalize("NFC", raw or "")
    name = re.split(r"[/\\]", name)[-1]
    name = "".join(
        ch for ch in name if unicodedata.category(ch) not in _NAME_REFUSED or ch in _NAME_JOINERS
    )
    name = name.translate(_RESERVED)
    stem, dot, ext = name.strip(" ").rpartition(".")
    if dot and ext.strip(" .") and not stem.strip(" ."):
        name = f"file.{ext.strip(' .')}"  # only an extension (the review's T2)
    name = name.strip(" .")
    if len(name) > NAME_MAX:
        ext = extension(name)
        if ext and len(ext) < 20:
            stem = name[: -(len(ext) + 1)]
            name = f"{stem[: NAME_MAX - len(ext) - 1].rstrip(' .')}.{ext}"
        else:
            name = name[:NAME_MAX].rstrip(" .")
    return name or f"file.{EXTENSIONS.get(mime, 'bin')}"


def ascii_name(name: str) -> str:
    """The name for the old `filename="..."` of a Content-Disposition: ASCII only."""
    flat = "".join(ch if 32 <= ord(ch) < 127 and ch not in '"\\' else "_" for ch in name)
    return flat or "file"


# --- the incoming files ----------------------------------------------------------------


def _mb(size: int) -> str:
    return f"{size / (1024 * 1024):.1f} MB"


class _Part(Protocol):
    """A file part of the form (Starlette's UploadFile): its name, size and bytes."""

    @property
    def filename(self) -> str | None: ...

    @property
    def size(self) -> int | None: ...

    @property
    def file(self) -> BinaryIO: ...


@dataclass
class Incoming:
    """One file of a request, copied onto the volume (`files/.incoming/<uuid>`)."""

    path: Path
    filename: str  # the cleaned name
    size: int
    sha256: str
    mime: str

    @property
    def key(self) -> list[Any]:
        """What the Idempotency-Key's fingerprint knows of the file."""
        return [self.filename, self.size, self.sha256]


def file_too_large(name: str) -> ApiError:
    limit = FILE_MAX_BYTES // (1024 * 1024)
    return ApiError(
        413,
        "file_too_large",
        f"{name}: over {limit} MB: compress it as you like, we do not take it",
    )


@dataclass(frozen=True)
class Decoded:
    """One file sent as base64 text (the MCP's `attach_file`): a part `FileBatch.take`
    copies, checks and types as it does a multipart one."""

    filename: str
    data: bytes

    @property
    def size(self) -> int:
        return len(self.data)

    @property
    def file(self) -> BinaryIO:
        return io.BytesIO(self.data)


# The base64 length of a file at the cap: a longer text is over it, refused undecoded.
_BASE64_MAX = 4 * ((FILE_MAX_BYTES + 2) // 3)


def decode_base64(name: str, text: str) -> Decoded:
    """A file sent as base64 text: its name must carry an extension (the type of a text or
    a page is read by it), else 400 `no_extension`; white space dropped (a wrapped text),
    then the standard alphabet with its padding, else 400 `bad_base64`; a text longer than
    the cap's is the API's 413 `file_too_large`. Empty, the type and the cap itself are
    `FileBatch.take`'s, as for a multipart part."""
    shown = name.strip() or "the file"
    if not extension(re.split(r"[/\\]", name)[-1].strip(" .")).isalnum():
        raise bad_request("no_extension", f"{shown}: the name has no extension")
    compact = "".join(text.split())
    if len(compact) > _BASE64_MAX:
        raise file_too_large(shown)
    try:
        data = base64.b64decode(compact, validate=True)
    except ValueError:  # binascii.Error, or a character outside ASCII
        raise bad_request("bad_base64", f"{shown}: content_base64 is not base64") from None
    return Decoded(name, data)


def storage_full(message: str) -> ApiError:
    return ApiError(507, "storage_full", message)


def check_floor(settings: Settings, incoming: int) -> None:
    """507 `storage_full` when `incoming` more bytes would leave the volume under the
    free-space floor: SQLite and the nightly backup must keep their room (the second
    guard; the file space's quota is the first)."""
    free = shutil.disk_usage(settings.data_dir).free
    if free - incoming < FREE_SPACE_FLOOR_BYTES:
        raise storage_full(
            f"the server's disk is nearly full ({_mb(free)} free, {_mb(incoming)} sent): "
            "nothing was stored; an admin frees space (GET /api/admin/storage)"
        )


@dataclass
class FileBatch:
    """The files of one request on their way in. `take` copies them into
    `.incoming/`; `cleanup` (always, in a `finally`) removes whatever a write did not
    rename into `files/` (a refusal, a replay, a failure)."""

    settings: Settings
    files: list[Incoming] = field(default_factory=list)
    _paths: list[Path] = field(default_factory=list)

    def take(self, parts: Sequence[_Part]) -> list[Incoming]:
        """Check the parts' sizes and the free space, then copy each one and read its
        type. Refusals name the file: 413 `file_too_large`, 400 `empty_file`,
        400 `bad_file_type`, 507 `storage_full`."""
        if len(parts) > REQUEST_MAX_FILES:
            raise bad_request("bad_request", f"at most {REQUEST_MAX_FILES} files in one request")
        for part in parts:
            name = part.filename or "file"
            if part.size is not None and part.size > FILE_MAX_BYTES:
                raise file_too_large(name)
            if part.size == 0:
                raise bad_request("empty_file", f"{name}: the file is empty")
        check_floor(self.settings, sum(part.size or 0 for part in parts))
        self.settings.incoming_dir.mkdir(parents=True, exist_ok=True)
        for part in parts:
            self.files.append(self._copy(part))
        return self.files

    def _copy(self, part: _Part) -> Incoming:
        raw = part.filename or ""
        shown = raw or "file"
        target = self.settings.incoming_dir / uuid.uuid4().hex
        self._paths.append(target)
        digest = hashlib.sha256()
        size = 0
        head = bytearray()
        # Plain text and a page must be UTF-8 all through; only a name that says so is decoded.
        decoded = extension(raw) in TEXT_TYPES or extension(raw) in HTML_EXTS
        decoder = codecs.getincrementaldecoder("utf-8")() if decoded else None
        utf8 = decoder is not None
        source = part.file
        source.seek(0)
        with target.open("xb") as out:
            while chunk := source.read(CHUNK_BYTES):
                size += len(chunk)
                if size > FILE_MAX_BYTES:
                    raise file_too_large(shown)
                digest.update(chunk)
                out.write(chunk)
                if len(head) < HEAD_BYTES:
                    head += chunk[: HEAD_BYTES - len(head)]
                if decoder is not None and utf8:
                    try:
                        decoder.decode(chunk)
                    except UnicodeDecodeError:
                        utf8 = False
        if decoder is not None and utf8:
            try:
                decoder.decode(b"", final=True)
            except UnicodeDecodeError:
                utf8 = False
        if size == 0:
            raise bad_request("empty_file", f"{shown}: the file is empty")
        mime = sniff(bytes(head), raw, utf8=utf8)
        if mime is None:
            raise bad_request(
                "bad_file_type",
                f"{shown}: not a file type the tracker takes (images png, jpeg, gif, webp; "
                "pdf, zip, docx, xlsx, pptx, mp4, mov, heic, txt, csv, md, html)",
            )
        return Incoming(target, clean_filename(raw, mime), size, digest.hexdigest(), mime)

    def cleanup(self) -> None:
        for path in self._paths:
            try:
                path.unlink(missing_ok=True)
            except OSError as exc:  # the sweep takes it after an hour
                log.warning("incoming file %s left behind: %s", path.name, type(exc).__name__)


# --- the objects -----------------------------------------------------------------------

_SELECT = (
    "SELECT a.*, u.name AS uploader_name, u.username AS uploader_username "
    "FROM attachments a JOIN users u ON u.id = a.uploader_id"
)


def file_url(attachment_id: int) -> str:
    return f"/files/{attachment_id}"


def serialize(row: sqlite3.Row) -> dict[str, Any]:
    """The contract's Attachment: `url` is relative (`/files/<id>`)."""
    attachment_id = int(row["id"])
    return {
        "id": attachment_id,
        "task_id": row["task_id"],
        "comment_id": row["comment_id"],
        "filename": row["filename"],
        "mime": row["mime"],
        "size": int(row["size"]),
        "sha256": row["sha256"],
        "is_image": row["mime"] in IMAGE_TYPES,
        "uploader": {
            "id": row["uploader_id"],
            "name": row["uploader_name"],
            "username": row["uploader_username"],
        },
        "created_at": row["created_at"],
        "url": file_url(attachment_id),
    }


def _json_ids(ids: Iterable[int]) -> str:
    return "[" + ",".join(str(int(i)) for i in ids) + "]"


def load_task_files(conn: sqlite3.Connection, task_ids: Sequence[int]) -> dict[int, list[Any]]:
    """The task-level files (no comment) of each task, oldest first, in one query."""
    result: dict[int, list[Any]] = {task_id: [] for task_id in task_ids}
    if not result:
        return result
    rows = conn.execute(
        f"{_SELECT} WHERE a.deleted_at IS NULL AND a.comment_id IS NULL "
        "AND a.task_id IN (SELECT value FROM json_each(?)) ORDER BY a.id",
        (_json_ids(result),),
    ).fetchall()
    for row in rows:
        result[int(row["task_id"])].append(serialize(row))
    return result


def load_comment_files(
    conn: sqlite3.Connection, comment_ids: Sequence[int]
) -> dict[int, list[Any]]:
    """Each comment's files, in the order they were sent, in one query (like
    `load_mentions`)."""
    result: dict[int, list[Any]] = {comment_id: [] for comment_id in comment_ids}
    if not result:
        return result
    rows = conn.execute(
        f"{_SELECT} WHERE a.deleted_at IS NULL "
        "AND a.comment_id IN (SELECT value FROM json_each(?)) ORDER BY a.id",
        (_json_ids(result),),
    ).fetchall()
    for row in rows:
        result[int(row["comment_id"])].append(serialize(row))
    return result


def task_files(conn: sqlite3.Connection, task_id: int) -> list[dict[str, Any]]:
    """Every live file of the task, its comments' included, in upload order (the MCP's
    `get_task.files`)."""
    rows = conn.execute(
        f"{_SELECT} WHERE a.deleted_at IS NULL AND a.task_id = ? ORDER BY a.id", (task_id,)
    ).fetchall()
    return [serialize(row) for row in rows]


def live_file(conn: sqlite3.Connection, attachment_id: int, seen: Seen) -> sqlite3.Row | None:
    """The row a `GET /files/<id>` serves: not deleted, its task still there and on a
    board in `seen` (TT-93)."""
    row: sqlite3.Row | None = conn.execute(
        "SELECT a.* FROM attachments a JOIN tasks t ON t.id = a.task_id "
        f"WHERE a.id = ? AND a.deleted_at IS NULL AND {seen_sql('t.board_id', seen)}",
        (attachment_id,),
    ).fetchone()
    return row


def file_path(settings: Settings, attachment_id: int) -> Path:
    """Where a file's bytes live: built from the integer id alone."""
    return settings.files_dir / str(int(attachment_id))


# --- the file space: eviction ----------------------------------------------------------


@dataclass(frozen=True)
class Evicted:
    """A file whose bytes an upload's room took (its row is gone with them)."""

    id: int
    task_id: int
    filename: str
    size: int
    live: bool  # a live file (else it was in the trash)


def make_room(
    conn: sqlite3.Connection,
    settings: Settings,
    needed: int,
    *,
    protect: Iterable[int] = (),
) -> list[Evicted]:
    """Make `needed` bytes fit the file space, inside the write's transaction: the trash
    first (the oldest delete first), then live files (the oldest upload first), never
    one in `protect`. The rows go now, each live file's `attachment_removed` event
    (`reason: evicted`, no actor, told to nobody) with them; the caller unlinks the bytes
    after the commit (`forget`). 507 `storage_full` when the request alone is over the
    whole space, or when the space cannot be freed."""
    if needed <= 0:
        return []  # nothing new to store (the files the request sent are there already)
    quota = settings.files_quota_bytes
    if needed > quota:
        raise storage_full(
            f"these files take {_mb(needed)}, more than the team's whole file space "
            f"({_mb(quota)}): nothing was stored; send fewer or smaller files"
        )
    used = int(conn.execute("SELECT coalesce(sum(size), 0) FROM attachments").fetchone()[0])
    over = used + needed - quota
    if over <= 0:
        return []
    kept = set(protect)
    chosen: list[sqlite3.Row] = []
    freed = 0
    for order in (
        "WHERE deleted_at IS NOT NULL ORDER BY deleted_at, id",
        "WHERE deleted_at IS NULL ORDER BY created_at, id",
    ):
        for row in conn.execute(f"SELECT * FROM attachments {order}"):
            if freed >= over:
                break
            if int(row["id"]) in kept:
                continue
            chosen.append(row)
            freed += int(row["size"])
    if freed < over:
        raise storage_full(
            f"the team's file space ({_mb(quota)}) is full and these files do not fit: "
            "nothing was stored"
        )
    evicted: list[Evicted] = []
    for row in chosen:
        attachment_id, task_id = int(row["id"]), int(row["task_id"])
        live = row["deleted_at"] is None
        conn.execute("DELETE FROM attachments WHERE id = ?", (attachment_id,))
        if live and conn.execute("SELECT 1 FROM tasks WHERE id = ?", (task_id,)).fetchone():
            payload = {
                "attachment_id": attachment_id,
                "filename": row["filename"],
                "comment_id": row["comment_id"],
                "reason": "evicted",
            }
            queue_deliveries(conn, [emit(conn, task_id, None, "attachment_removed", payload)])
        evicted.append(
            Evicted(attachment_id, task_id, str(row["filename"]), int(row["size"]), live)
        )
    return evicted


def forget(settings: Settings, evicted: Sequence[Evicted]) -> None:
    """After the commit: the evicted files' bytes go, one log line each."""
    quota = _mb(settings.files_quota_bytes)
    for item in evicted:
        file_path(settings, item.id).unlink(missing_ok=True)
        where = "a live file" if item.live else "from the trash"
        log.info(
            "attachment #%d %r (%s, task #%d, %s) evicted: the file space (%s) was full",
            item.id,
            item.filename,
            _mb(item.size),
            item.task_id,
            where,
            quota,
        )


# --- the writes ------------------------------------------------------------------------


def store_files(
    conn: sqlite3.Connection,
    settings: Settings,
    actor: User,
    task_id: int,
    comment_id: int | None,
    files: Sequence[Incoming],
    created_at: str,
) -> list[int]:
    """The rows of `files` and their renames into `files/<id>`, inside the caller's
    transaction (a rename that fails rolls the rows back; a commit that fails after it
    leaves bytes without a row, which the sweep removes)."""
    settings.files_dir.mkdir(parents=True, exist_ok=True)
    ids: list[int] = []
    for item in files:
        cur = conn.execute(
            "INSERT INTO attachments (task_id, comment_id, uploader_id, filename, mime, size, "
            "sha256, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                task_id,
                comment_id,
                actor.id,
                item.filename,
                item.mime,
                item.size,
                item.sha256,
                created_at,
            ),
        )
        attachment_id = cur.lastrowid
        assert attachment_id is not None
        os.replace(item.path, file_path(settings, attachment_id))
        ids.append(attachment_id)
    return ids


def request_hash(operation: str, body: str | None, files: Sequence[Incoming]) -> str:
    """The Idempotency-Key's fingerprint of a multipart create: the operation, the text
    (a comment's) and each file's name, size and sha256, in the order sent."""
    shape: dict[str, Any] = {"files": [item.key for item in files]}
    if body is not None:
        shape["body"] = body
    return idempotency.fingerprint(operation, shape)


def _own_comment(conn: sqlite3.Connection, actor: User, task_id: int, comment_id: int) -> None:
    """The comment a file joins: on this task (else 404) and the uploader's (else 403)."""
    found = conn.execute(
        "SELECT author_id FROM comments WHERE id = ? AND task_id = ?", (comment_id, task_id)
    ).fetchone()
    if found is None:
        raise not_found(f"comment #{comment_id} on task #{task_id}")
    if int(found[0]) != actor.id:
        raise ApiError(
            403,
            "forbidden",
            f"comment #{comment_id} is another person's: a file joins only a comment your "
            "person wrote (or the task itself, without comment_id)",
        )


def _require_files(files: Sequence[Incoming]) -> None:
    if not files:
        raise bad_request(
            "bad_request", f"send 1 to {REQUEST_MAX_FILES} files as multipart parts named `files`"
        )


def add_task_files(
    conn: sqlite3.Connection,
    settings: Settings,
    actor: User,
    task_id: int,
    files: Sequence[Incoming],
    *,
    idempotency_key: str | None = None,
    dispatcher: Dispatcher | None = None,
    announce: bool = True,
    seen: Seen,
    comment_id: int | None = None,
) -> WriteResult:
    """Attach files to a task; answer 201 `{attachments: [...]}` in the order sent. Bytes
    the task already holds on a task-level file answer that file with `existing: true`
    (no row, no event; the same bytes twice in one request too). The new files make one
    `attachment_added` event, told at once to the task's people as a comment is (the
    uploader's held changes on the task go first).

    `comment_id` (the MCP's `attach_file`): the files join that comment of the task, one
    the uploader wrote (a comment shows what its author sent: another's 403 `forbidden`,
    one of another task 404); they never dedupe, and the event names the comment.

    `announce=False` (TT-20c: the photo of a task the bot's /new wizard has just
    created, whose own message is enough): the uploader's held changes on the task are
    released first as their runs' folds (`close_window`: the create is told as it would
    be), then the event is written for the history and stamped, told to nobody; the
    result's `event_ids` are the folds' carriers, for the caller to dispatch."""
    _require_files(files)
    key = parse_idempotency_key(idempotency_key)
    operation = f"POST /api/tasks/{task_id}/attachments"
    if comment_id is not None:
        operation += f"?comment_id={comment_id}"
    fingerprint = request_hash(operation, None, files) if key else ""
    evicted: list[Evicted] = []
    event_ids: list[int] = []
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        found = conn.execute("SELECT board_id FROM tasks WHERE id = ?", (task_id,)).fetchone()
        if found is None or int(found[0]) not in seen:  # TT-93: as a missing task
            raise not_found(f"task #{task_id}")
        if comment_id is not None:
            _own_comment(conn, actor, task_id, comment_id)
        if key is not None:
            stored = idempotency.lookup(conn, actor.id, key, fingerprint)
            if stored is not None:
                return WriteResult(stored.body, stored.status, (), replayed=True)
        # Which file answers each part: an existing row, an earlier part of this request,
        # or a new row (always, for a comment's files).
        answers: list[tuple[str, int]] = []  # ("row", id) | ("part", index into fresh)
        fresh: list[Incoming] = []
        sent: dict[str, int] = {}
        for item in files:
            row = conn.execute(
                "SELECT id FROM attachments WHERE task_id = ? AND comment_id IS NULL "
                "AND deleted_at IS NULL AND sha256 = ? ORDER BY id LIMIT 1",
                (task_id, item.sha256),
            ).fetchone()
            if comment_id is not None:
                answers.append(("part", len(fresh)))
                fresh.append(item)
            elif row is not None:
                answers.append(("row", int(row["id"])))
            elif item.sha256 in sent:
                answers.append(("again", sent[item.sha256]))
            else:
                sent[item.sha256] = len(fresh)
                answers.append(("part", len(fresh)))
                fresh.append(item)
        existing = [ident for kind, ident in answers if kind == "row"]
        evicted = make_room(conn, settings, sum(item.size for item in fresh), protect=existing)
        now = to_iso(datetime.now(UTC))
        ids = store_files(conn, settings, actor, task_id, comment_id, fresh, now)
        if ids:
            payload: dict[str, Any] = {
                "attachment_ids": ids,
                "names": [item.filename for item in fresh],
            }
            if comment_id is not None:
                payload["comment_id"] = comment_id
            if not announce:
                # Before the event: it is a boundary of the fold, and a held change
                # behind a boundary is never told.
                event_ids += close_window(conn, task_id, actor.id)
            added = emit(conn, task_id, actor.id, "attachment_added", payload)
            if announce:
                event_ids.append(added)
                queue_deliveries(conn, event_ids)
            else:
                conn.execute("UPDATE events SET notified_at = ? WHERE id = ?", (now, added))
        rows = {
            int(row["id"]): serialize(row)
            for row in conn.execute(
                f"{_SELECT} WHERE a.id IN (SELECT value FROM json_each(?))",
                (_json_ids([*ids, *existing]),),
            )
        }
        out: list[dict[str, Any]] = []
        for kind, ident in answers:
            if kind == "row":
                out.append({**rows[ident], "existing": True})
            elif kind == "again":
                out.append({**rows[ids[ident]], "existing": True})
            else:
                out.append(rows[ids[ident]])
        answer: dict[str, Any] = {"attachments": out}
        if key is not None:
            idempotency.remember(conn, actor.id, key, fingerprint, 201, answer)
    forget(settings, evicted)
    if ids:
        log.info(
            "task #%d: %d file(s) attached by user #%d (%s)",
            task_id,
            len(ids),
            actor.id,
            _mb(sum(item.size for item in fresh)),
        )
    if dispatcher is not None:
        dispatcher.dispatch(event_ids)
    return WriteResult(answer, 201, tuple(event_ids))


def add_comment_with_files(
    conn: sqlite3.Connection,
    settings: Settings,
    actor: User,
    task_id: int,
    body: str | None,
    files: Sequence[Incoming],
    *,
    idempotency_key: str | None = None,
    dispatcher: Dispatcher | None = None,
    seen: Seen,
) -> WriteResult:
    """A comment with its files (the text optional when there is a file): ONE
    `comment_added` whose payload names the files; comments never dedupe (a comment shows
    what its author sent). The comment's writing is app/comments.py's `add_comment`."""
    from app.comments import add_comment  # late: app.comments reads the files of a comment

    return add_comment(
        conn,
        actor,
        task_id,
        {"body": body} if body is not None else {},
        idempotency_key=idempotency_key,
        dispatcher=dispatcher,
        files=FilesToStore(settings, files),
        seen=seen,
    )


@dataclass(frozen=True)
class FilesToStore:
    """A comment's files and where they go (app/comments.py `add_comment`)."""

    settings: Settings
    files: Sequence[Incoming]


def delete_attachment(
    conn: sqlite3.Connection, actor: User, attachment_id: int, seen: Seen
) -> None:
    """Put a file in the trash: `deleted_at`, and a silent `attachment_removed` event
    naming who deleted it (TT-20: anyone active may; the history records who). The bytes
    stay 30 days (`sweep_files`) unless an eviction takes them first. 404 for a file
    that is not there (never was, already deleted, or its task is gone)."""
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        row = live_file(conn, attachment_id, seen)
        if row is None:
            raise not_found(f"file #{attachment_id}")
        conn.execute(
            "UPDATE attachments SET deleted_at = ? WHERE id = ?",
            (to_iso(datetime.now(UTC)), attachment_id),
        )
        payload = {
            "attachment_id": attachment_id,
            "filename": row["filename"],
            "comment_id": row["comment_id"],
            "reason": "deleted",
        }
        event_id = emit(conn, int(row["task_id"]), actor.id, "attachment_removed", payload)
        queue_deliveries(conn, [event_id])
    log.info(
        "attachment #%d %r of task #%d deleted by user #%d (kept %d days in the trash)",
        attachment_id,
        row["filename"],
        row["task_id"],
        actor.id,
        TRASH_KEEP.days,
    )


# --- the sweep and the numbers ---------------------------------------------------------

_ID_NAME = re.compile(r"[1-9][0-9]{0,18}")


@dataclass(frozen=True)
class Sweep:
    """What one sweep removed."""

    trash: int  # rows past the 30 days, with their bytes
    orphans: int  # bytes no row names
    incoming: int  # `.incoming` leftovers
    bytes: int

    def line(self) -> str:
        return (
            f"files sweep: {self.trash} from the trash (past {TRASH_KEEP.days} days), "
            f"{self.orphans} without a row, {self.incoming} unfinished upload(s); "
            f"{_mb(self.bytes)} freed"
        )


def _old(path: Path, before: float) -> bool:
    try:
        return path.stat().st_mtime < before
    except OSError:
        return False


def _unlink(path: Path) -> int:
    """Remove one file; its size, 0 when it could not go (tried again next sweep)."""
    try:
        size = path.stat().st_size
        path.unlink()
    except FileNotFoundError:
        return 0
    except OSError as exc:
        log.warning("files sweep: %s not removed: %s", path.name, type(exc).__name__)
        return 0
    return size


def sweep_files(settings: Settings, now: datetime | None = None) -> Sweep:
    """The trash's rows and bytes past `TRASH_KEEP`; bytes in `files/` that no row
    names and `.incoming/` leftovers, both older than an hour (an upload in flight
    writes its bytes a moment before its row commits). One log line."""
    moment = (now or datetime.now(UTC)).astimezone(UTC)
    before = (moment - INCOMING_MAX_AGE).timestamp()
    freed = 0
    conn = connect(settings.db_path)
    try:
        with conn:
            conn.execute("BEGIN IMMEDIATE")
            expired = [
                int(row[0])
                for row in conn.execute(
                    "SELECT id FROM attachments WHERE deleted_at IS NOT NULL AND deleted_at <= ?",
                    (to_iso(moment - TRASH_KEEP),),
                )
            ]
            conn.executemany("DELETE FROM attachments WHERE id = ?", [(i,) for i in expired])
        for attachment_id in expired:
            freed += _unlink(file_path(settings, attachment_id))
        orphans = 0
        if settings.files_dir.is_dir():
            known = {int(row[0]) for row in conn.execute("SELECT id FROM attachments")}
            for path in settings.files_dir.iterdir():
                if not _ID_NAME.fullmatch(path.name) or not path.is_file():
                    continue
                if int(path.name) in known or not _old(path, before):
                    continue
                # Read the rows again for this one: an upload may have committed meanwhile.
                if conn.execute(
                    "SELECT 1 FROM attachments WHERE id = ?", (int(path.name),)
                ).fetchone():
                    continue
                size = _unlink(path)
                freed += size
                orphans += 1 if size else 0
    finally:
        conn.close()
    incoming = 0
    if settings.incoming_dir.is_dir():
        for path in settings.incoming_dir.iterdir():
            if path.is_file() and _old(path, before):
                size = _unlink(path)
                freed += size
                incoming += 1 if size else 0
    sweep = Sweep(len(expired), orphans, incoming, freed)
    log.info("%s", sweep.line())
    return sweep


def _folder(path: Path) -> tuple[int, int]:
    """(files, bytes) of the regular files right in `path`."""
    count = size = 0
    if path.is_dir():
        for item in path.iterdir():
            try:
                if item.is_file():
                    count += 1
                    size += item.stat().st_size
            except OSError:
                continue
    return count, size


def storage_report(settings: Settings) -> dict[str, Any]:
    """`GET /api/admin/storage`: the volume and what fills it, in bytes. The volume's
    numbers are what the OS says of `DATA_DIR` (on Railway it may report the host's
    disk: the quota is the first guard, the floor the second)."""
    usage = shutil.disk_usage(settings.data_dir)
    db_bytes = sum(
        path.stat().st_size
        for path in (
            settings.db_path,
            Path(f"{settings.db_path}-wal"),
            Path(f"{settings.db_path}-shm"),
        )
        if path.is_file()
    )
    backups_count, backups_bytes = _folder(settings.backups_dir)
    _, avatars_bytes = _folder(settings.avatars_dir)
    on_disk_count, on_disk_bytes = _folder(settings.files_dir)
    incoming_count, incoming_bytes = _folder(settings.incoming_dir)
    conn = connect(settings.db_path)
    try:
        live = conn.execute(
            "SELECT count(*), coalesce(sum(size), 0) FROM attachments WHERE deleted_at IS NULL"
        ).fetchone()
        trash = conn.execute(
            "SELECT count(*), coalesce(sum(size), 0) FROM attachments WHERE deleted_at IS NOT NULL"
        ).fetchone()
    finally:
        conn.close()
    return {
        "volume": {"total": usage.total, "used": usage.used, "free": usage.free},
        "db_bytes": db_bytes,
        "backups": {"count": backups_count, "bytes": backups_bytes},
        "avatars_bytes": avatars_bytes,
        "files": {
            "live": {"count": int(live[0]), "bytes": int(live[1])},
            "trash": {"count": int(trash[0]), "bytes": int(trash[1])},
            "on_disk": {"count": on_disk_count, "bytes": on_disk_bytes},
            "incoming": {"count": incoming_count, "bytes": incoming_bytes},
            "quota_bytes": settings.files_quota_bytes,
            "file_max_bytes": FILE_MAX_BYTES,
            "floor_bytes": FREE_SPACE_FLOOR_BYTES,
        },
    }


def storage_line(report: dict[str, Any]) -> str:
    """The storage numbers in one log line (at startup and after each nightly backup)."""
    files = report["files"]
    volume = report["volume"]
    return (
        f"files: {files['live']['count']} live ({_mb(files['live']['bytes'])} of "
        f"{_mb(files['quota_bytes'])}), {files['trash']['count']} in the trash "
        f"({_mb(files['trash']['bytes'])}), {files['on_disk']['count']} on disk "
        f"({_mb(files['on_disk']['bytes'])}); volume {_mb(volume['used'])} of "
        f"{_mb(volume['total'])} used, {_mb(volume['free'])} free; backups: "
        f"{report['backups']['count']} images ({_mb(report['backups']['bytes'])})"
    )


def after_backup(settings: Settings) -> Sweep:
    """The sweep and the storage line, at startup and after each nightly backup."""
    sweep = sweep_files(settings)
    log.info("%s", storage_line(storage_report(settings)))
    return sweep
