"""The team page (TT-107): who owns which board and the house rules for agents, the text the
agent kit's "Team and boards" and `get_contract` carry.

It is stored in the instance (`team_page`, one row, in the backup image) and edited by an
admin (the site's Settings, `GET` / `PUT /api/team`, the kit's `tasks team`). While nothing
is stored, the file `TEAM_FILE` names is the text, read as it always was; storing wins over
the file, clearing (`text: null`) goes back to it. `team_text` is the ONE reader: the kit
(app/bot/kit.py) and the contract (app/mcp/contract.py) both ask it, so they never differ.

An api token reads the page as the kit carries it (app/bot/kit.py `split_team`): the title
and intro before the first `## ` line stay out, as they stay out of every kit (the marketing
file names its private board there). A token's write replaces that part alone: the hidden
head is kept as it is, so a token's text must then start at a `## ` heading, and a token
cannot clear a page whose head it cannot see; the admin's session reads and writes the
whole text.

A write names the `revision` it read (0 while nothing was ever stored): another admin's
save in between is 409 `stale` with the page as it is now (in the caller's form). The text
is at most `TEAM_TEXT_MAX` UTF-8 bytes (the team file's own budget,
tests/test_docs_budget.py), line ends made LF, no control or invisible formatting character
(Unicode Cc, Cf, Zl, Zp) but a tab and the line end; the kit renders it exactly as it
renders the file (`render_team`: from the first `## ` on, headings one level down, never
read for marks), and the contract parses its tables and `## Agent rules` as it parses the
file's. Each save is an `admin_events` row (`team_page`: session or key, bytes).
"""

from __future__ import annotations

import logging
import sqlite3
import unicodedata
from pathlib import Path
from typing import Any

from app import instance
from app.admin import record_admin_event
from app.bot.kit import split_team
from app.config import PROJECT_ROOT
from app.db import now_iso
from app.errors import ApiError, bad_request
from app.users import User
from app.writes import check_fields

log = logging.getLogger(__name__)

TEAM_TEXT_MAX = 4096  # UTF-8 bytes: docs/TEAM.md's budget, what a file passes today
FIELDS = ("text", "revision")
# Refused in the text: controls and invisible formatting (bidi overrides, zero-widths, the
# line and paragraph separators); a tab and the line end are the text's own.
_REFUSED_CATEGORIES = frozenset({"Cc", "Cf", "Zl", "Zp"})


def _stored(conn: sqlite3.Connection) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT p.text, p.revision, p.updated_at, p.updated_by, u.name FROM team_page p "
        "LEFT JOIN users u ON u.id = p.updated_by WHERE p.id = 1"
    ).fetchone()


def _file_text(root: Path) -> str:
    """The instance's team file (TEAM_FILE, a relative path from `root`); empty when it is
    not set, or missing (logged: the kit still goes out, `{TEAM}` says there is none)."""
    name = instance.team_file()
    if not name:
        return ""
    path = Path(name) if Path(name).is_absolute() else root / name
    try:
        return path.read_text(encoding="utf-8")
    except OSError as exc:
        log.warning("TEAM_FILE %s cannot be read (%s): the kit goes without the team", name, exc)
        return ""


def team_text(conn: sqlite3.Connection | None = None, root: Path = PROJECT_ROOT) -> str:
    """The team's text: the stored page when there is one, else the team file (empty for
    none). Without `conn` (no database at hand) the file alone."""
    if conn is not None:
        row = _stored(conn)
        if row is not None and row["text"] is not None:
            return str(row["text"])
    return _file_text(root)


def _hidden(text: str) -> str:
    """The part of `text` no kit and no token carries (empty when there is none)."""
    head, _ = split_team(text)
    return head if head.strip() else ""


def team_page(
    conn: sqlite3.Connection, root: Path = PROJECT_ROOT, *, bearer: bool = False
) -> dict[str, Any]:
    """`GET /api/team`: `{text, source, revision, max_bytes, file}`, `source` `stored`,
    `file` or `none`; a stored page also `updated_at` and `updated_by` `{id, name}`. For an
    api token (`bearer`) the text is the kit's part, with `hidden_head: true` when the
    page has a head it does not show."""
    row = _stored(conn)
    stored = row is not None and row["text"] is not None
    text = str(row["text"]) if stored and row is not None else _file_text(root)
    page: dict[str, Any] = {
        "text": split_team(text)[1].strip("\n") if bearer else text,
        "source": "stored" if stored else "file" if text else "none",
        "revision": int(row["revision"]) if row is not None else 0,
        "max_bytes": TEAM_TEXT_MAX,
        "file": instance.team_file() or None,
    }
    if bearer and _hidden(text):
        page["hidden_head"] = True
    if stored and row is not None:
        page["updated_at"] = row["updated_at"]
        if row["updated_by"] is not None:
            page["updated_by"] = {"id": int(row["updated_by"]), "name": row["name"]}
    return page


def _clean(value: object) -> str | None:
    """The text as stored: LF line ends, the trailing blank lines dropped; `None` clears.
    400 `bad_team` for anything else than a string, an empty one, a control or invisible
    formatting character or more than TEAM_TEXT_MAX bytes."""
    if value is None:
        return None
    if not isinstance(value, str):
        raise bad_request("bad_team", "text is the page as a string, or null to clear it")
    text = value.replace("\r\n", "\n").replace("\r", "\n").rstrip()
    if not text:
        raise bad_request(
            "bad_team", "the text is empty: send the page, or null to go back to the team file"
        )
    for ch in text:
        if ch not in "\n\t" and unicodedata.category(ch) in _REFUSED_CATEGORIES:
            raise bad_request(
                "bad_team",
                f"the text has an invisible or control character (U+{ord(ch):04X}): plain "
                "text only",
            )
    _fits(text)
    return text


def _fits(text: str) -> None:
    size = len(text.encode("utf-8"))
    if size > TEAM_TEXT_MAX:
        raise bad_request(
            "bad_team",
            f"the team page is {size} bytes, at most {TEAM_TEXT_MAX}: shorten it",
        )


def _keep_head(current: str, text: str | None) -> str | None:
    """A token's write: the page's hidden head stays, the token's text replaces the rest.
    A page with a head: the text must start at a `## ` heading (else it would join the head,
    out of every kit), and clearing is the website's."""
    head = _hidden(current)
    if not head:
        return text
    if text is None:
        raise ApiError(
            403,
            "session_required",
            "the team page has a part before its first `## ` heading that an API token cannot "
            "see: an admin clears it on the website (Settings, Team page)",
        )
    if not text.startswith("## "):
        raise bad_request(
            "bad_team",
            "this page keeps a part before its first `## ` heading that an API token cannot "
            "see: start the text at a `## ` heading (or edit the whole page on the website)",
        )
    joined = f"{head.rstrip()}\n\n{text}"
    _fits(joined)
    return joined


def save_team_page(
    conn: sqlite3.Connection,
    actor: User,
    body: dict[str, Any],
    root: Path = PROJECT_ROOT,
    *,
    bearer: bool = False,
) -> dict[str, Any]:
    """`PUT /api/team {text, revision}` (an admin): store the text (`null`: clear, back to
    the file). `revision` is the one read; another is 409 `stale` with `team`, the page
    now. The same text again writes nothing. An api token (`bearer`) writes the kit's part
    alone (`_keep_head`). Answers as `team_page`."""
    check_fields(body, FIELDS)
    if "text" not in body or "revision" not in body:
        raise bad_request("bad_request", "send text (null clears) and the revision you read")
    revision = body["revision"]
    if not isinstance(revision, int) or isinstance(revision, bool) or revision < 0:
        raise bad_request("bad_request", "revision is the whole number GET /api/team gave")
    text = _clean(body["text"])
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        row = _stored(conn)
        current = int(row["revision"]) if row is not None else 0
        if revision != current:
            raise ApiError(
                409,
                "stale",
                f"the team page changed since you read it (you sent revision {revision}, it "
                f"is at {current} now): nothing was written; read it again and redo the edit",
                extra={"team": team_page(conn, root, bearer=bearer)},
            )
        if bearer:
            text = _keep_head(team_text(conn, root), text)
        before = row["text"] if row is not None else None
        if text != before:
            conn.execute(
                "INSERT INTO team_page (id, text, revision, updated_by, updated_at) "
                "VALUES (1, ?, 1, ?, ?) ON CONFLICT (id) DO UPDATE SET text = excluded.text, "
                "revision = team_page.revision + 1, updated_by = excluded.updated_by, "
                "updated_at = excluded.updated_at",
                (text, actor.id, now_iso()),
            )
            size = len((text or "").encode("utf-8"))
            via = "key" if bearer else "session"
            record_admin_event(
                conn, actor, "team_page", None, {"via": via, "bytes": size, "cleared": text is None}
            )
            what = "cleared (the team file answers)" if text is None else "saved"
            log.info("team page %s by user #%d via %s (%d bytes)", what, actor.id, via, size)
    return team_page(conn, root, bearer=bearer)
