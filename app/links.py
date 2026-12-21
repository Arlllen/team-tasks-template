"""The link index (TT-21): the links and the Monday file names a text holds, with who and when.

The owner, 2026-09-23: "three months ago the copywriter sent texts: which ones, where,
into which spreadsheet - nobody knows". Every link and file name a task's description or
a comment holds is a row of `links` (migration 17), with the person and the time of the
write that added it, so the search (app/search.py, docs/API.md "Search") can answer who
sent which link when, and `GET /api/tasks/{id}/links` lists one task's.

- `extract(text)`: what a text holds, `[(kind, value)]` in the order the values first
  appear, each once:
  - `link`: `http(s)://` up to whitespace or one of `<>()[]"'` and a backtick (so a
    Markdown link `[label](url)` gives its url), then the trailing `.,;:!?` stripped;
    and the hosts the team pastes without a scheme, `docs.google.com/`,
    `drive.google.com/`, `figma.com/` (`www.` in front too) and `t.me/`, when no letter,
    digit, `/`, `@` or `.` stands right before them (so not inside a URL, an e-mail
    address or a longer host), stored as written (`url_of` puts `https://` in front);
  - `file`: the names of the `files:` bit of a Monday footer line (`Imported from
    Monday, item ...; files: a.png, b.pdf; links: ...`, scripts/monday_import.py) and of
    a line `Files: a.png, b.pdf` (the attachments of a Monday update, as the import
    writes them into the comment), split at ", " (a name holding ", " splits wrongly:
    accepted). Any text is read the same way, a description or a comment.
  The MCP's `get_task` answers its `links` through the same extractor
  (app/mcp/tools.py), so a task's links and the index never disagree.
- `sync_links(conn, task_id, comment_id, text, author_id, at)`: one text's rows kept in
  step with it (a description: `comment_id` None), inside the caller's write
  transaction: a value still in the text keeps its row (its first author and time), a
  new one gets `author_id` and `at`, the rest go. Called where the mentions are
  (app/tasks.py create and a description change, app/comments.py, app/importer.py).
- `backfill_links`: the rows of every text already written (migration 17 and the restore
  of an image written before it): a description's values are its creator's at the
  task's `created_at`, a comment's its author's at its time.
- `load_links` (a task's own, for `GET /api/tasks/{id}/links`) and `delete_family_links`
  (`delete_task`, before the comments go: the rows point at them and nothing cascades).
- `repeat_links` (TT-75): next week's copy of a Repeating task gets its source's
  description rows with their author and time, so "who sent which link when" stays true
  on every copy (a later edit of the copy keeps them through `sync_links`, by value).
"""

from __future__ import annotations

import re
import sqlite3
from typing import Any
from urllib.parse import urlsplit

KINDS: tuple[str, ...] = ("link", "file")

# A link runs to whitespace or one of these (the MCP's `_LINK` of TT-45).
_RUN = r"[^\s<>()\[\]\"'`]"
_URL = re.compile(rf"https?://{_RUN}+", re.IGNORECASE)
_BARE = re.compile(
    rf"(?<![^\W_])(?<![/@.])"
    rf"(?:(?:www\.)?(?:docs\.google\.com|drive\.google\.com|figma\.com)|t\.me)/{_RUN}*",
    re.IGNORECASE,
)
_SCHEME = re.compile(r"https?://", re.IGNORECASE)
_TRAIL = ".,;:!?"
MONDAY_FOOTER = "Imported from Monday, item "
_FOOTER_FILES = re.compile(r"; files: (.*?)(?:; links: |$)")
FILES_LINE = "Files: "
NAME_SEPARATOR = ", "


def url_of(value: str) -> str:
    """A link as a URL: a bare host (`docs.google.com/...`) with `https://` in front."""
    return value if _SCHEME.match(value) else f"https://{value}"


def host_of(kind: str, value: str) -> str | None:
    """A link's host, lower case (`docs.google.com`); None for a file name."""
    if kind != "link":
        return None
    try:
        return urlsplit(url_of(value)).hostname or None
    except ValueError:
        return None


def _names(bit: str) -> list[str]:
    return [name.strip() for name in bit.split(NAME_SEPARATOR) if name.strip()]


def _files(text: str) -> list[tuple[int, str]]:
    """The file names of a Monday footer line and of a `Files:` line, with where they are."""
    found: list[tuple[int, str]] = []
    offset = 0
    for line in text.split("\n"):
        lead = len(line) - len(line.lstrip())
        body = line.strip()
        start: int | None = None
        bit = ""
        if body.startswith(MONDAY_FOOTER):
            match = _FOOTER_FILES.search(body)
            if match:
                start, bit = match.start(1), match.group(1)
        elif body.startswith(FILES_LINE):
            start, bit = len(FILES_LINE), body[len(FILES_LINE) :]
        if start is not None:
            at = offset + lead + start
            for index, name in enumerate(_names(bit)):
                found.append((at + index, name))
        offset += len(line) + 1
    return found


def extract(text: str | None) -> list[tuple[str, str]]:
    """What `text` holds (see the module docstring): `[(kind, value)]`, each once, in the
    order the values first appear."""
    if not text:
        return []
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    found: list[tuple[int, str, str]] = []
    spans: list[tuple[int, int]] = []
    for match in _URL.finditer(text):
        spans.append(match.span())
        value = match.group(0).rstrip(_TRAIL)
        if _SCHEME.fullmatch(value) is None:  # a scheme alone ("https://...") is no link
            found.append((match.start(), "link", value))
    for match in _BARE.finditer(text):
        if any(start <= match.start() < end for start, end in spans):
            continue  # a host inside a URL's query (`?u=figma.com/x`)
        found.append((match.start(), "link", match.group(0).rstrip(_TRAIL)))
    found += [(at, "file", name) for at, name in _files(text)]
    found.sort(key=lambda item: item[0])
    seen: dict[tuple[str, str], None] = {}
    for _, kind, value in found:
        seen.setdefault((kind, value), None)
    return list(seen)


def _stored(conn: sqlite3.Connection, task_id: int, comment_id: int | None) -> list[sqlite3.Row]:
    if comment_id is None:
        return conn.execute(
            "SELECT id, kind, value FROM links WHERE task_id = ? AND comment_id IS NULL "
            "ORDER BY id",
            (task_id,),
        ).fetchall()
    return conn.execute(
        "SELECT id, kind, value FROM links WHERE comment_id = ? ORDER BY id", (comment_id,)
    ).fetchall()


def sync_links(
    conn: sqlite3.Connection,
    task_id: int,
    comment_id: int | None,
    text: str | None,
    author_id: int,
    at: str,
) -> int:
    """Keep one text's rows in step with it (the caller owns the transaction): a value
    still in the text keeps its row, a new one is stored with `author_id` and `at`, the
    rest go. Returns how many rows it stored."""
    wanted = extract(text)
    stored = _stored(conn, task_id, comment_id)
    keep = set(wanted)
    gone = [(int(row["id"]),) for row in stored if (row["kind"], row["value"]) not in keep]
    if gone:
        conn.executemany("DELETE FROM links WHERE id = ?", gone)
    have = {(row["kind"], row["value"]) for row in stored}
    new = [(kind, value) for kind, value in wanted if (kind, value) not in have]
    conn.executemany(
        "INSERT INTO links (kind, value, host, task_id, comment_id, author_id, found_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        [
            (kind, value, host_of(kind, value), task_id, comment_id, author_id, at)
            for kind, value in new
        ],
    )
    return len(new)


def repeat_links(conn: sqlite3.Connection, source_id: int, task_id: int) -> int:
    """The description rows of `source_id` copied to `task_id` (TT-75: a Repeating task's
    copy, same description), each with its author and time, in their order (the caller
    owns the transaction). Returns how many rows it stored."""
    cur = conn.execute(
        "INSERT INTO links (kind, value, host, task_id, comment_id, author_id, found_at) "
        "SELECT kind, value, host, ?, NULL, author_id, found_at FROM links "
        "WHERE task_id = ? AND comment_id IS NULL ORDER BY id",
        (task_id, source_id),
    )
    return cur.rowcount


def backfill_links(conn: sqlite3.Connection) -> int:
    """The rows of every description and comment already written (migration 17, and the
    restore of an image written before it). Returns how many rows it stored."""
    stored = 0
    tasks = conn.execute(
        "SELECT id, description, creator_id, created_at FROM tasks "
        "WHERE description IS NOT NULL ORDER BY id"
    ).fetchall()
    for row in tasks:
        stored += sync_links(
            conn,
            int(row["id"]),
            None,
            row["description"],
            int(row["creator_id"]),
            row["created_at"],
        )
    comments = conn.execute(
        "SELECT id, task_id, author_id, body, created_at FROM comments ORDER BY id"
    ).fetchall()
    for row in comments:
        stored += sync_links(
            conn,
            int(row["task_id"]),
            int(row["id"]),
            row["body"],
            int(row["author_id"]),
            row["created_at"],
        )
    return stored


def link_json(row: sqlite3.Row) -> dict[str, Any]:
    """A `links` row joined with its author (`author_name`, `author_username`) as the
    wire's link: `{kind, url, filename, host, where, comment_id, author, found_at}`."""
    is_link = row["kind"] == "link"
    return {
        "kind": row["kind"],
        "url": url_of(row["value"]) if is_link else None,
        "filename": None if is_link else row["value"],
        "host": row["host"],
        "where": "description" if row["comment_id"] is None else "comment",
        "comment_id": row["comment_id"],
        "author": {
            "id": row["author_id"],
            "name": row["author_name"],
            "username": row["author_username"],
        },
        "found_at": row["found_at"],
    }


def load_links(conn: sqlite3.Connection, task_id: int) -> list[dict[str, Any]]:
    """A task's own links and file names (its description's and its comments'), in
    `found_at`, then id order (`GET /api/tasks/{id}/links`)."""
    rows = conn.execute(
        "SELECT l.*, u.name AS author_name, u.username AS author_username FROM links l "
        "JOIN users u ON u.id = l.author_id WHERE l.task_id = ? ORDER BY l.found_at, l.id",
        (task_id,),
    ).fetchall()
    return [link_json(row) for row in rows]


def delete_family_links(conn: sqlite3.Connection, task_id: int) -> None:
    """The rows of a task, its subtasks and all their comments (`delete_task`, before the
    comments and the tasks go: the rows point at both)."""
    conn.execute(
        "DELETE FROM links WHERE task_id IN (SELECT id FROM tasks WHERE id = ? OR parent_id = ?)",
        (task_id, task_id),
    )
