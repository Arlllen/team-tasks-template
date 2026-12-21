"""The search (TT-21): words, links and file names across every task, with their context.

The owner, 2026-09-23: agents must answer "which texts did the copywriter send three
months ago, where, into which spreadsheet" with the task, the description, who posted
it, when and in which comment. `GET /api/search` (app/api/search.py), the MCP's
`search_tasks` and the CLI's `tasks find` answer it; docs/API.md "Search (TT-21)" is the
contract. The rules, in short:

- Hits. A `description` hit is a task (its own text: the title and the description),
  a `comment` hit a comment (the body), a `link` / `file` hit one row of the link index
  (app/links.py; its own text: the value and the text it was found in, which for a
  description's value is the description hit's own text), a `people` hit a task whose
  words all name its people or sit in its title. `kind` picks them: `all` description,
  comment and people hits; `text` without people; `links` / `files` the index's rows.
- Words. `q` split at whitespace, casefolded, repeats dropped. A hit matches when every
  word is found (a casefold substring) in its own text or in its task's title, or names
  one of the task's people (equals a word of the creator's or an assignee's name, or the
  username with or without `@`), and at least one word is found in its own text. A
  people hit, one per task and only without a description hit: every word is in the
  title or names a person, at least one names a person. An empty `q` (allowed with a
  filter) matches every hit of its kind but people.
- Who and when (what `by`, `since`, `until` and the order read): a description or people
  hit, the task's creator and `created_at`; a comment hit, its author and time; a link or
  file hit, the row's `author_id` and `found_at`. Days are Kyiv days, both ends included.
- The order: `at` newest first, then the task id, then the comment id, descending (at
  one moment a comment's hit before its task's own), then the index's row order.
- A link hit names its own link (`link`, the URL with `https://` before a bare host) and a
  file hit its file (`file`); their snippet is centred on that value; `links` stays every
  URL of the field. A snippet puts ` | ` where a title gives way to its description (and a
  file's name to its text).
- Files (TT-20a): `kind=files` also yields every live attachment (app/attachments.py),
  its own text its name and the text it came with (its comment's body, else the task's
  title and description), its who and when the uploader and the upload; its `file` has
  the attachment's `id`. A Monday file name of the index keeps `id: null` (the tracker
  does not hold those bytes). The trigram prefilter never narrows the attachments (their
  names are not in the FTS tables): the predicate judges each one.

The engine. One match predicate, in Python, on every path: `_matches`. FTS5 with the
`trigram` tokenizer (SQLite >= 3.34) is only a prefilter of the candidates: trigram
misses a word under 3 characters and folds case its own way, so it is used only when
every word has 3+ characters and `w.casefold() == w.lower()`, and a candidate still
passes the predicate. `setup_search` creates the two external-content FTS5 tables over
`tasks` (title, description) and `comments` (body) with the FTS5 docs' three sync
triggers each at startup, never in a migration (a host without FTS5 would fail it and
never start) and never in the backup image, then rebuilds both. A DB without them (one
that only went through `migrate()`: a restore, most tests) or a host without FTS5 scans:
the search looks for the tables per call, and an FTS error falls back to the scan.
"""

from __future__ import annotations

import logging
import re
import sqlite3
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from typing import Any

from app import clock
from app.boards import Seen, seen_sql
from app.config import Settings
from app.db import MAX_ROW_ID, connect, to_iso
from app.errors import bad_request
from app.links import url_of
from app.statuses import open_sql
from app.tasks import TASK_COLUMNS, TASK_FROM, board_id_for, serialize_rows
from app.users import User, list_assignable_users, list_unassignable_users, not_in_team

log = logging.getLogger(__name__)

KINDS: tuple[str, ...] = ("all", "text", "links", "files")
# The query parameters of GET /api/search (any other is 400 `unknown_param`).
SEARCH_PARAMS: tuple[str, ...] = (
    "q",
    "kind",
    "board",
    "by",
    "since",
    "until",
    "include_done",
    "limit",
    "offset",
)
WORDS_MAX = 10
Q_MAX = 200
LIMIT_DEFAULT = 50
LIMIT_MAX = 200
SNIPPET_WORDS = 40
SNIPPET_BEFORE = 12  # of the 40, before the word that holds the first match
# Between two parts of a hit's text in its snippet (a task's title and description, a
# file's name and its text), so a title never reads as the description's first words.
SNIPPET_SEPARATOR = "|"
# The shortest word the trigram prefilter can find.
TRIGRAM = 3
ENGINES: tuple[str, ...] = ("fts", "scan")

TASKS_FTS = "tasks_fts"
COMMENTS_FTS = "comments_fts"
# The FTS5 docs' external-content tables and their three sync triggers each (the tasks
# update trigger only for the two indexed columns, so status and order writes leave it).
SETUP_SQL: tuple[str, ...] = (
    f"CREATE VIRTUAL TABLE IF NOT EXISTS {TASKS_FTS} USING fts5("
    "title, description, content='tasks', content_rowid='id', tokenize='trigram')",
    f"CREATE VIRTUAL TABLE IF NOT EXISTS {COMMENTS_FTS} USING fts5("
    "body, content='comments', content_rowid='id', tokenize='trigram')",
    f"""CREATE TRIGGER IF NOT EXISTS {TASKS_FTS}_ai AFTER INSERT ON tasks BEGIN
        INSERT INTO {TASKS_FTS}(rowid, title, description)
        VALUES (new.id, new.title, new.description);
    END""",
    f"""CREATE TRIGGER IF NOT EXISTS {TASKS_FTS}_ad AFTER DELETE ON tasks BEGIN
        INSERT INTO {TASKS_FTS}({TASKS_FTS}, rowid, title, description)
        VALUES ('delete', old.id, old.title, old.description);
    END""",
    f"""CREATE TRIGGER IF NOT EXISTS {TASKS_FTS}_au AFTER UPDATE OF title, description
    ON tasks BEGIN
        INSERT INTO {TASKS_FTS}({TASKS_FTS}, rowid, title, description)
        VALUES ('delete', old.id, old.title, old.description);
        INSERT INTO {TASKS_FTS}(rowid, title, description)
        VALUES (new.id, new.title, new.description);
    END""",
    f"""CREATE TRIGGER IF NOT EXISTS {COMMENTS_FTS}_ai AFTER INSERT ON comments BEGIN
        INSERT INTO {COMMENTS_FTS}(rowid, body) VALUES (new.id, new.body);
    END""",
    f"""CREATE TRIGGER IF NOT EXISTS {COMMENTS_FTS}_ad AFTER DELETE ON comments BEGIN
        INSERT INTO {COMMENTS_FTS}({COMMENTS_FTS}, rowid, body) VALUES ('delete', old.id, old.body);
    END""",
    f"""CREATE TRIGGER IF NOT EXISTS {COMMENTS_FTS}_au AFTER UPDATE OF body ON comments BEGIN
        INSERT INTO {COMMENTS_FTS}({COMMENTS_FTS}, rowid, body) VALUES ('delete', old.id, old.body);
        INSERT INTO {COMMENTS_FTS}(rowid, body) VALUES (new.id, new.body);
    END""",
)
TRIGGERS: tuple[str, ...] = tuple(
    f"{table}_{suffix}" for table in (TASKS_FTS, COMMENTS_FTS) for suffix in ("ai", "ad", "au")
)

_DAY = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
_COUNT = re.compile(r"[0-9]{1,9}")
_ID = re.compile(r"[0-9]{1,19}")
_WORD = re.compile(r"[^\W_]+")  # a run of letters or digits (the MCP's name words, TT-60)


# --- the engine: the FTS5 index at startup --------------------------------------------


def fts_available() -> bool:
    """Whether this SQLite has FTS5 with the trigram tokenizer (3.34+), on a scratch DB."""
    probe = sqlite3.connect(":memory:")
    try:
        probe.execute("CREATE VIRTUAL TABLE probe USING fts5(x, tokenize='trigram')")
        return True
    except sqlite3.OperationalError:
        return False
    finally:
        probe.close()


def setup_search(conn: sqlite3.Connection) -> bool:
    """Create the FTS5 tables and their triggers when missing and rebuild both from the
    content tables (a table rebuild of a later migration drops the triggers: the next
    startup puts them back and re-reads every row). Without FTS5 the triggers a DB moved
    from another host may carry are dropped (they would fail every write) and the search
    scans. Returns whether the index is there."""
    if not fts_available():
        with conn:
            for trigger in TRIGGERS:
                conn.execute(f"DROP TRIGGER IF EXISTS {trigger}")
        return False
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        for statement in SETUP_SQL:
            conn.execute(statement)
        for table in (TASKS_FTS, COMMENTS_FTS):
            conn.execute(f"INSERT INTO {table}({table}) VALUES ('rebuild')")
    return True


def start_search(settings: Settings) -> str:
    """The lifespan's step after `init_db`: the index set up, one line naming the engine.
    A failure is logged and the search scans (the app starts all the same)."""
    version = sqlite3.sqlite_version
    conn = connect(settings.db_path)
    try:
        ready = setup_search(conn)
    except sqlite3.Error:
        log.exception("search: the fts5 index could not be set up; the search scans")
        ready = False
    finally:
        conn.close()
    line = (
        f"search: fts5 trigram index (sqlite {version})"
        if ready
        else f"search: scan (sqlite {version} has no fts5 trigram)"
    )
    log.info(line)
    return line


def _fts_ready(conn: sqlite3.Connection) -> bool:
    names = {
        str(row[0])
        for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name IN (?, ?)",
            (TASKS_FTS, COMMENTS_FTS),
        )
    }
    return names == {TASKS_FTS, COMMENTS_FTS}


# --- the query -------------------------------------------------------------------------


@dataclass(frozen=True)
class SearchQuery:
    """A parsed search. `words` are casefolded; `prefilter` says whether every word as
    typed can go through the trigram index (3+ characters, `casefold() == lower()`);
    `since` / `until` are the UTC bounds of the Kyiv days (`until` exclusive)."""

    words: tuple[str, ...] = ()
    prefilter: bool = False
    kind: str = "all"
    board_id: int | None = None
    seen: frozenset[int] = frozenset()  # TT-93: the boards the caller sees; none, no hit
    by: int | None = None
    since: str | None = None
    until: str | None = None
    include_done: bool = True
    limit: int = LIMIT_DEFAULT
    offset: int = 0


def parse_words(q: str | None) -> tuple[tuple[str, ...], bool]:
    """`q` as (the casefolded words, repeats dropped; whether the prefilter may run)."""
    text = q or ""
    if len(text) > Q_MAX:
        raise bad_request("bad_request", f"q is at most {Q_MAX} characters")
    typed = list(dict.fromkeys(text.split()))
    words = tuple(dict.fromkeys(word.casefold() for word in typed))
    if len(words) > WORDS_MAX:
        raise bad_request("bad_request", f"q is at most {WORDS_MAX} words")
    prefilter = bool(typed) and all(
        len(word) >= TRIGRAM and word.casefold() == word.lower() for word in typed
    )
    return words, prefilter


def _given(value: str | None) -> str | None:
    return value.strip() if value is not None and value.strip() else None


def _flag(name: str, value: str | None, default: bool) -> bool:
    given = _given(value)
    if given is None:
        return default
    lowered = given.lower()
    if lowered in ("1", "true"):
        return True
    if lowered in ("0", "false"):
        return False
    raise bad_request("bad_request", f"{name} must be 0 or 1")


def _count(name: str, value: str | None, default: int, low: int, high: int) -> int:
    given = _given(value)
    if given is None:
        return default
    if not _COUNT.fullmatch(given) or not low <= int(given) <= high:
        raise bad_request("bad_request", f"{name} must be a whole number from {low} to {high}")
    return int(given)


def _day(name: str, value: str) -> date:
    if _DAY.fullmatch(value):
        try:
            return date.fromisoformat(value)
        except ValueError:
            pass  # 2026-02-30
    raise bad_request("bad_range", clock.zoned(f"{name} must be a date YYYY-MM-DD, a Kyiv day"))


def day_start(day: date) -> str:
    """The UTC instant a Kyiv day starts at (the team's clock, app/clock.py)."""
    return to_iso(datetime.combine(day, time(0), tzinfo=clock.team_zone()))


def since_bound(name: str, value: str) -> str:
    """A list's `*_since` day (TT-77: `GET /api/tasks`, the MCP's `list_tasks`), a Kyiv
    day `YYYY-MM-DD`, as the UTC instant it starts; else 400 `bad_range`."""
    return day_start(_day(name, value.strip()))


def resolve_by(conn: sqlite3.Connection, me: User, value: str) -> int:
    """`by`: a user id, `me` or `@username` (any case; the `@` may be left out), among the
    people the tracker names: the ones a task can go to and the teammates who left.
    Anyone else is refused in the MCP's words (`unknown_assignee`)."""
    if value.casefold() == "me":
        return me.id
    people = [*list_assignable_users(conn), *list_unassignable_users(conn)]
    if _ID.fullmatch(value):
        wanted = int(value)
        if any(person.id == wanted for person in people) and wanted <= MAX_ROW_ID:
            return wanted
        raise bad_request("unknown_assignee", not_in_team(wanted))
    handle = value.removeprefix("@").casefold()
    for person in people:
        if handle and (person.username or "").casefold() == handle:
            return person.id
    raise bad_request("unknown_assignee", f"{value[:40]!r} matches nobody in the team")


def parse_search(
    conn: sqlite3.Connection, me: User, params: Mapping[str, str], seen: Seen
) -> SearchQuery:
    """The parameters of `GET /api/search` (already checked for unknown and repeated
    names) as a `SearchQuery`, or the 400 the contract names (docs/API.md, Search)."""
    words, prefilter = parse_words(params.get("q"))
    kind = _given(params.get("kind")) or "all"
    if kind not in KINDS:
        raise bad_request("bad_request", f"kind must be one of: {', '.join(KINDS)}")
    include_done = _flag("include_done", params.get("include_done"), True)
    limit = _count("limit", params.get("limit"), LIMIT_DEFAULT, 1, LIMIT_MAX)
    offset = _count("offset", params.get("offset"), 0, 0, 10**9)
    since_raw, until_raw = _given(params.get("since")), _given(params.get("until"))
    since = _day("since", since_raw) if since_raw else None
    until = _day("until", until_raw) if until_raw else None
    if since is not None and until is not None and until < since:
        raise bad_request("bad_range", "until is before since")
    board = _given(params.get("board"))
    board_id = board_id_for(conn, board, seen) if board else None
    by_raw = _given(params.get("by"))
    by = resolve_by(conn, me, by_raw) if by_raw else None
    if not words and by is None and since is None and until is None and kind in ("all", "text"):
        raise bad_request(
            "bad_request",
            "q is empty: send words, or by, since or until, or kind links / files "
            "(there is no feed of everything)",
        )
    return SearchQuery(
        words=words,
        prefilter=prefilter,
        kind=kind,
        board_id=board_id,
        seen=seen,
        by=by,
        since=day_start(since) if since else None,
        until=day_start(until + timedelta(days=1)) if until else None,
        include_done=include_done,
        limit=limit,
        offset=offset,
    )


# --- the match -------------------------------------------------------------------------


@dataclass(frozen=True)
class Person:
    role: str  # creator / assignee
    id: int
    name: str
    username: str | None
    tokens: frozenset[str]

    @property
    def shown(self) -> str:
        return f"{self.name} (@{self.username})" if self.username else self.name


def person_tokens(name: str, username: str | None) -> frozenset[str]:
    """What names a person: a word of the name (split at spaces, and runs of letters or
    digits), the username with and without `@`; casefolded."""
    folded = name.casefold()
    tokens = set(folded.split()) | set(_WORD.findall(folded))
    if username:
        handle = username.casefold()
        tokens |= {handle, f"@{handle}"}
    return frozenset(tokens)


@dataclass
class TaskText:
    id: int
    title: str
    description: str | None
    people: list[Person] = field(default_factory=lambda: [])

    @property
    def own(self) -> str:
        """A description hit's own text: the title, then the description."""
        return self.title if not self.description else f"{self.title}\n{self.description}"

    @property
    def parts(self) -> tuple[str, ...]:
        """The same text as its snippet shows it: the title, then the description."""
        return (self.title, self.description or "")

    def names(self, word: str) -> bool:
        return any(word in person.tokens for person in self.people)


def _matches(words: Sequence[str], own: str, task: TaskText) -> bool:
    """THE predicate (both engines): every word in the hit's own text, in the task's title
    or naming one of its people, and one word at least in its own text. No word: a hit."""
    if not words:
        return True
    folded, title = own.casefold(), task.title.casefold()
    in_own = False
    for word in words:
        if word in folded:
            in_own = True
        elif word not in title and not task.names(word):
            return False
    return in_own


def _people_match(words: Sequence[str], task: TaskText) -> list[Person]:
    """A people hit's people: every word in the title or naming a person, one at least
    naming one; the people named (none: no people hit)."""
    if not words:
        return []
    title = task.title.casefold()
    if not all(word in title or task.names(word) for word in words):
        return []
    return [person for person in task.people if any(w in person.tokens for w in words)]


def snippet(parts: tuple[str, ...], words: Sequence[str], anchor: str | None = None) -> str:
    """Up to SNIPPET_WORDS words of the text `parts` make, in order, around the word that
    holds `anchor` (a link or file hit's own value, so two hits of one text show each its
    own place), else the first word that holds a match, else the start; whitespace
    collapsed, `...` where cut, SNIPPET_SEPARATOR before a part that starts inside the
    window (not a word of the count)."""
    tokens: list[str] = []
    starts: set[int] = set()  # where each later part's first word sits in `tokens`
    for part in parts:
        split = part.split()
        if split and tokens:
            starts.add(len(tokens))
        tokens.extend(split)
    if not tokens:
        return ""
    first: int | None = None
    if anchor and anchor.split():
        head = anchor.split()[0]
        first = next((i for i, t in enumerate(tokens) if head in t), None)
    if first is None:
        folded = [token.casefold() for token in tokens]
        first = next((i for i, t in enumerate(folded) if any(w in t for w in words)), None)
    start = max(0, min((first or 0) - SNIPPET_BEFORE, len(tokens) - SNIPPET_WORDS))
    end = min(len(tokens), start + SNIPPET_WORDS)
    shown = " ".join(
        f"{SNIPPET_SEPARATOR} {token}" if at in starts and at > start else token
        for at, token in enumerate(tokens[start:end], start)
    )
    return f"{'... ' if start else ''}{shown}{' ...' if end < len(tokens) else ''}"


# --- the candidates ------------------------------------------------------------------


def _ids_in(column: str) -> str:
    return f"{column} IN (SELECT value FROM json_each(?))"


def _json(ids: Iterable[int]) -> str:
    return "[" + ",".join(str(int(i)) for i in ids) + "]"


def _conditions(query: SearchQuery, who: str, when: str) -> tuple[list[str], list[Any]]:
    """The filters every kind of hit shares, on its task `t` and its own who and when."""
    where: list[str] = [seen_sql("t.board_id", query.seen)]  # TT-93: always first
    params: list[Any] = []
    if query.board_id is not None:
        where.append("t.board_id = ?")
        params.append(query.board_id)
    if not query.include_done:
        where.append(open_sql("t"))  # TT-38a: every closed task, Done and the team's closing
    if query.by is not None:
        where.append(f"{who} = ?")
        params.append(query.by)
    if query.since is not None:
        where.append(f"{when} >= ?")
        params.append(query.since)
    if query.until is not None:
        where.append(f"{when} < ?")
        params.append(query.until)
    return where, params


def _sql(base: str, where: list[str]) -> str:
    return f"{base} WHERE {' AND '.join(where)}" if where else base


def _fts_ids(conn: sqlite3.Connection, table: str, words: Sequence[str]) -> set[int]:
    expression = " OR ".join('"' + word.replace('"', '""') + '"' for word in words)
    rows = conn.execute(f"SELECT rowid FROM {table} WHERE {table} MATCH ?", (expression,))
    return {int(row[0]) for row in rows}


def _named_tasks(conn: sqlite3.Connection, words: Sequence[str]) -> set[int]:
    """The tasks one of whose people a word names (a people hit's candidates)."""
    users = [
        int(row["id"])
        for row in conn.execute("SELECT id, name, username FROM users")
        if any(w in person_tokens(str(row["name"]), row["username"]) for w in words)
    ]
    if not users:
        return set()
    rows = conn.execute(
        f"SELECT id FROM tasks WHERE {_ids_in('creator_id')} UNION "
        f"SELECT task_id FROM task_assignees WHERE {_ids_in('user_id')}",
        (_json(users), _json(users)),
    )
    return {int(row[0]) for row in rows}


@dataclass(frozen=True)
class Candidates:
    tasks: list[sqlite3.Row]  # description and people hits: id, creator_id, created_at
    comments: list[sqlite3.Row]  # id, task_id, author_id, body, created_at
    links: list[sqlite3.Row]  # the index's rows of the kind, with the comment's body
    # TT-20a: the live attachments (kind files), with their comment's body
    files: list[sqlite3.Row] = field(default_factory=lambda: [])


def _candidates(conn: sqlite3.Connection, query: SearchQuery, fts: bool) -> Candidates:
    """The rows that may hold a hit, the filters applied: every row (the scan) or the ones
    the trigram index names (the prefilter), which the predicate then judges alike."""
    task_ids: set[int] = set()
    comment_ids: set[int] = set()
    if fts:
        task_ids = _fts_ids(conn, TASKS_FTS, query.words)
        comment_ids = _fts_ids(conn, COMMENTS_FTS, query.words)
    tasks: list[sqlite3.Row] = []
    comments: list[sqlite3.Row] = []
    links: list[sqlite3.Row] = []
    files: list[sqlite3.Row] = []
    if query.kind in ("all", "text"):
        where, params = _conditions(query, "t.creator_id", "t.created_at")
        if fts:
            wanted = task_ids | (_named_tasks(conn, query.words) if query.kind == "all" else set())
            where.append(_ids_in("t.id"))
            params.append(_json(wanted))
        base = "SELECT t.id, t.creator_id, t.created_at FROM tasks t"
        tasks = conn.execute(_sql(base, where), params).fetchall()
        where, params = _conditions(query, "c.author_id", "c.created_at")
        if fts:
            where.append(_ids_in("c.id"))
            params.append(_json(comment_ids))
        base = (
            "SELECT c.id, c.task_id, c.author_id, c.body, c.created_at FROM comments c "
            "JOIN tasks t ON t.id = c.task_id"
        )
        comments = conn.execute(_sql(base, where), params).fetchall()
    else:
        where, params = _conditions(query, "l.author_id", "l.found_at")
        where.insert(0, "l.kind = ?")
        params.insert(0, "link" if query.kind == "links" else "file")
        if fts:
            where.append(
                f"((l.comment_id IS NULL AND {_ids_in('l.task_id')}) OR {_ids_in('l.comment_id')})"
            )
            params.extend([_json(task_ids), _json(comment_ids)])
        base = (
            "SELECT l.id, l.kind, l.value, l.task_id, l.comment_id, l.author_id, l.found_at, "
            "c.body AS comment_body FROM links l JOIN tasks t ON t.id = l.task_id "
            "LEFT JOIN comments c ON c.id = l.comment_id"
        )
        links = conn.execute(_sql(base, where), params).fetchall()
        if query.kind == "files":
            where, params = _conditions(query, "a.uploader_id", "a.created_at")
            where.insert(0, "a.deleted_at IS NULL")
            base = (
                "SELECT a.id, a.filename, a.task_id, a.comment_id, a.uploader_id, a.created_at, "
                "c.body AS comment_body FROM attachments a JOIN tasks t ON t.id = a.task_id "
                "LEFT JOIN comments c ON c.id = a.comment_id"
            )
            files = conn.execute(_sql(base, where), params).fetchall()
    return Candidates(tasks, comments, links, files)


def _task_texts(conn: sqlite3.Connection, ids: set[int]) -> dict[int, TaskText]:
    """The title, the description and the people of each task (creator first, then the
    assignees in the order they were added)."""
    texts: dict[int, TaskText] = {}
    marks = _json(ids)
    for row in conn.execute(
        "SELECT t.id, t.title, t.description, u.id AS uid, u.name, u.username FROM tasks t "
        f"JOIN users u ON u.id = t.creator_id WHERE {_ids_in('t.id')}",
        (marks,),
    ):
        task = TaskText(int(row["id"]), str(row["title"]), row["description"])
        task.people.append(_person("creator", row))
        texts[task.id] = task
    for row in conn.execute(
        "SELECT ta.task_id, u.id AS uid, u.name, u.username FROM task_assignees ta "
        f"JOIN users u ON u.id = ta.user_id WHERE {_ids_in('ta.task_id')} "
        "ORDER BY ta.task_id, ta.added_at, ta.rowid",
        (marks,),
    ):
        texts[int(row["task_id"])].people.append(_person("assignee", row))
    return texts


def _person(role: str, row: sqlite3.Row) -> Person:
    name = str(row["name"])
    return Person(
        role, int(row["uid"]), name, row["username"], person_tokens(name, row["username"])
    )


# --- the hits -------------------------------------------------------------------------


@dataclass(frozen=True)
class Hit:
    task_id: int
    where: str  # description / comment / people / link / file
    at: str
    author_id: int
    comment_id: int | None
    snippet: str
    row_id: int = 0  # the index's row (link / file hits), the order at one moment
    value: str | None = None  # a file hit's name
    file_id: int | None = None  # TT-20a: an attachment's id (a Monday name has none)


@dataclass(frozen=True)
class Found:
    total: int
    hits: list[dict[str, Any]]
    engine: str

    def answer(self) -> dict[str, Any]:
        return {"total": self.total, "hits": self.hits}


def _found_in(task: TaskText, row: sqlite3.Row) -> tuple[str, ...]:
    """The text an index row or a file was found in, as its snippet's parts: its comment's
    body, else the task's title and description."""
    return task.parts if row["comment_id"] is None else (str(row["comment_body"] or ""),)


def _hits(conn: sqlite3.Connection, query: SearchQuery, found: Candidates) -> list[Hit]:
    words = query.words
    ids = {int(r["id"]) for r in found.tasks}
    ids |= {int(r["task_id"]) for r in (*found.comments, *found.links, *found.files)}
    texts = _task_texts(conn, ids)
    hits: list[Hit] = []
    for row in found.tasks:
        task = texts[int(row["id"])]
        at, who = str(row["created_at"]), int(row["creator_id"])
        if _matches(words, task.own, task):
            hits.append(Hit(task.id, "description", at, who, None, snippet(task.parts, words)))
        elif query.kind == "all":
            named = _people_match(words, task)
            if named:
                shown = ", ".join(f"{person.role} {person.shown}" for person in named)
                hits.append(Hit(task.id, "people", at, who, None, shown))
    for row in found.comments:
        task = texts[int(row["task_id"])]
        body = str(row["body"])
        if _matches(words, body, task):
            at, who, cid = str(row["created_at"]), int(row["author_id"]), int(row["id"])
            hits.append(Hit(task.id, "comment", at, who, cid, snippet((body,), words)))
    for row in found.links:
        task = texts[int(row["task_id"])]
        value = str(row["value"])
        parts = _found_in(task, row)
        if _matches(words, "\n".join((value, *parts)), task):
            hits.append(
                Hit(
                    task.id,
                    str(row["kind"]),
                    str(row["found_at"]),
                    int(row["author_id"]),
                    row["comment_id"],
                    snippet(parts, words, anchor=value),
                    row_id=int(row["id"]),
                    value=value,
                )
            )
    for row in found.files:
        task = texts[int(row["task_id"])]
        name = str(row["filename"])
        parts = (name, *_found_in(task, row))
        if _matches(words, "\n".join(parts), task):
            hits.append(
                Hit(
                    task.id,
                    "file",
                    str(row["created_at"]),
                    int(row["uploader_id"]),
                    row["comment_id"],
                    snippet(parts, words, anchor=name),
                    value=name,
                    file_id=int(row["id"]),
                )
            )
    hits.sort(key=lambda hit: hit.row_id)
    hits.sort(key=lambda hit: (hit.at, hit.task_id, hit.comment_id or 0), reverse=True)
    return hits


def _users(conn: sqlite3.Connection, ids: set[int]) -> dict[int, dict[str, Any]]:
    rows = conn.execute(
        f"SELECT id, name, username FROM users WHERE {_ids_in('id')}", (_json(ids),)
    )
    return {
        int(r["id"]): {"id": r["id"], "name": r["name"], "username": r["username"]} for r in rows
    }


def _field_links(conn: sqlite3.Connection, page: Sequence[Hit]) -> dict[tuple[int, int], list[str]]:
    """The URLs indexed from each hit's field: (task id, comment id or 0) -> URLs."""
    tasks = {hit.task_id for hit in page if hit.comment_id is None}
    comments = {hit.comment_id for hit in page if hit.comment_id is not None}
    links: dict[tuple[int, int], list[str]] = {}
    rows = conn.execute(
        "SELECT task_id, comment_id, value FROM links WHERE kind = 'link' AND "
        f"((comment_id IS NULL AND {_ids_in('task_id')}) OR {_ids_in('comment_id')}) "
        "ORDER BY id",
        (_json(tasks), _json(c for c in comments if c is not None)),
    )
    for row in rows:
        key = (int(row["task_id"]), int(row["comment_id"] or 0))
        links.setdefault(key, []).append(url_of(str(row["value"])))
    return links


def _page_tasks(conn: sqlite3.Connection, ids: set[int]) -> dict[int, dict[str, Any]]:
    """The page's tasks as `GET /api/tasks` lists them (one `serialize_rows` call),
    without the description and with the board's name."""
    rows = conn.execute(
        f"SELECT {TASK_COLUMNS}, b.name AS board_name {TASK_FROM} WHERE {_ids_in('t.id')}",
        (_json(ids),),
    ).fetchall()
    tasks: dict[int, dict[str, Any]] = {}
    for task, row in zip(serialize_rows(conn, rows), rows, strict=True):
        task.pop("description")
        task["board_name"] = row["board_name"]
        tasks[int(task["id"])] = task
    return tasks


def _serialize(conn: sqlite3.Connection, page: Sequence[Hit]) -> list[dict[str, Any]]:
    tasks = _page_tasks(conn, {hit.task_id for hit in page})
    comment_ids = {hit.comment_id for hit in page if hit.comment_id is not None}
    comments = {
        int(r["id"]): r
        for r in conn.execute(
            f"SELECT id, author_id, created_at FROM comments WHERE {_ids_in('id')}",
            (_json(comment_ids),),
        )
    }
    people = {hit.author_id for hit in page} | {int(r["author_id"]) for r in comments.values()}
    users = _users(conn, people)
    links = _field_links(conn, page)
    out: list[dict[str, Any]] = []
    for hit in page:
        comment = None
        if hit.comment_id is not None:
            row = comments[hit.comment_id]
            comment = {
                "id": hit.comment_id,
                "author": users[int(row["author_id"])],
                "created_at": row["created_at"],
            }
        field_links = (
            [] if hit.where == "people" else links.get((hit.task_id, hit.comment_id or 0), [])
        )
        out.append(
            {
                "task": tasks[hit.task_id],
                "where": hit.where,
                "at": hit.at,
                "author": users[hit.author_id],
                "comment": comment,
                "snippet": hit.snippet,
                "links": field_links,
                # MUST-FIX 1 (the TT-21 review): a link hit names its own link
                "link": url_of(hit.value) if hit.where == "link" and hit.value else None,
                "file": {"id": hit.file_id, "filename": hit.value} if hit.where == "file" else None,
            }
        )
    return out


def search(conn: sqlite3.Connection, query: SearchQuery, *, engine: str | None = None) -> Found:
    """The hits of `query`, newest first, `total` before the page. `engine` "scan" never
    uses the index (the parity test's second leg); None and "fts" use it when the tables
    are there and every word can be prefiltered. The predicate is the same either way."""
    if engine is not None and engine not in ENGINES:
        raise ValueError(f"unknown search engine {engine!r}")
    fts = engine != "scan" and query.prefilter and _fts_ready(conn)
    try:
        candidates = _candidates(conn, query, fts)
    except sqlite3.OperationalError:
        if not fts:
            raise
        log.warning("search: the fts5 index failed; scanning", exc_info=True)
        fts = False
        candidates = _candidates(conn, query, fts)
    hits = _hits(conn, query, candidates)
    page = hits[query.offset : query.offset + query.limit]
    return Found(len(hits), _serialize(conn, page), "fts" if fts else "scan")
