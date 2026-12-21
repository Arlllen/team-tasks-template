"""Boards: the list with open-task counts, creation by an admin, and (TT-93) who sees
a private board: `visible_board_ids`, the one rule every door asks.

A board's slug is derived from its name once, at creation (lower-case ASCII
letters and digits joined by hyphens, app/config.py `slugify`), and never changes. An
old database's seeded boards carry hand-picked slugs, so a new name is checked for a
duplicate by name; a slug already taken gets the first free `-2`, `-3` suffix.
"""

from __future__ import annotations

import logging
import sqlite3
from typing import Any

from app.config import PrivateBoardSeed, slugify
from app.db import is_row_id, now_iso
from app.errors import ApiError, bad_request, not_found
from app.statuses import open_sql
from app.users import User, get_user
from app.writes import check_fields

log = logging.getLogger(__name__)

BOARD_NAME_MAX = 100
# The boards' order everywhere a list names them (alias `b`): the admin's, then creation.
BOARD_ORDER = "b.position, b.id"
PATCH_FIELDS: tuple[str, ...] = ("name", "load", "after")

# The ids of the boards a caller sees (`visible_board_ids`).
Seen = frozenset[int]


def visible_board_ids(
    conn: sqlite3.Connection, user: User | None, bearer: bool, *, hearing: bool = False
) -> Seen:
    """The boards this caller sees (TT-93). An api token (`bearer`: the kit's CLI, the
    MCP, whoever it acts for, the admin's included): the public boards only. A person in
    a session (the site, the bot): the public boards and the private ones they view; the
    admin: every board; nobody (`user` None): the public boards. Every list, count,
    search, link, export and notification asks this, and a task on a board outside it
    is 404 (docs/DECISIONS.md, Boards). `hearing` (the notifications): a private board's
    news goes to its viewers only, so the admin hears it only as one of them."""
    if bearer or user is None:
        rows = conn.execute("SELECT id FROM boards WHERE private = 0")
    elif user.is_admin and not hearing:
        rows = conn.execute("SELECT id FROM boards")
    else:
        rows = conn.execute(
            "SELECT id FROM boards WHERE private = 0 OR id IN "
            "(SELECT board_id FROM board_viewers WHERE user_id = ?)",
            (user.id,),
        )
    return frozenset(int(row[0]) for row in rows)


def sees_board(conn: sqlite3.Connection, user_id: int, board_id: int) -> bool:
    """Whether a person, in a session (the site, the bot), sees the board:
    `visible_board_ids` for them (TT-93: who may hold or be named on its tasks)."""
    return board_id in visible_board_ids(conn, get_user(conn, user_id), bearer=False)


def check_assignees_see(conn: sqlite3.Connection, board_id: int, user_ids: list[int]) -> None:
    """TT-93 (the owner: a person who cannot see the board would never get the task): on a
    private board every new assignee is a viewer or the admin, else 400
    `assignee_cannot_see` naming the person and the board. Call inside the write's
    transaction, before anything is written: the refusal is the whole call's."""
    board = conn.execute("SELECT name, private FROM boards WHERE id = ?", (board_id,)).fetchone()
    if board is None or not board["private"]:
        return
    for user_id in user_ids:
        if not sees_board(conn, user_id, board_id):
            person = get_user(conn, user_id)
            name = person.name if person is not None else f"user #{user_id}"
            raise bad_request(
                "assignee_cannot_see",
                f"{name} cannot see {board['name']} and would never get this task: add them "
                "to its viewers, or pick a viewer",
            )


def seen_sql(column: str, seen: Seen) -> str:
    """`column IN (1, 3)`, the seen boards as a SQL condition (the ids are integers read
    from the DB, written inline); no board at all is `0`, false."""
    if not seen:
        return "0"
    return f"{column} IN ({', '.join(str(int(i)) for i in sorted(seen))})"


# TT-93: the bot's padlock, the site's LockMark as a character (app/static/js/components/
# board.js): a private board's name carries it wherever the bot names a board.
LOCK_MARK = "\U0001f512"


def board_label(name: object, private: object) -> str:
    """A board's name as the bot shows it: the padlock first for a private board."""
    return f"{LOCK_MARK} {name}" if private else str(name)


def _first_word(name: object) -> str:
    words = str(name or "").split()
    return words[0].casefold() if words else ""


def _the_one(ids: list[int]) -> int | None:
    return ids[0] if len(ids) == 1 else None


def seed_private_board(conn: sqlite3.Connection, seed: PrivateBoardSeed) -> bool:
    """TT-93: create the configured private board once, when its owner exists, with the
    viewers that exist then: the owner, and the one person (not disabled) whose first name
    is a spelling of the seed's second viewer, when exactly one is; whoever is missing the
    admin adds through the viewers surface. A board already there is never edited (a
    viewer the admin took off stays off, a later one is not added); no owner, or two of
    them, creates nothing. Returns whether it created the board.

    Made already: a private board holds the seed's slug or its `-N` form. A public board
    holding the slug (an admin's key may create one, TT-106) does not stop it: the private
    board takes the next free slug, with one log line saying so."""
    private = [str(row[0]) for row in conn.execute("SELECT slug FROM boards WHERE private = 1")]
    if any(_slug_or_suffixed(slug, seed.slug) for slug in private):
        return False
    people = conn.execute("SELECT id, name, username FROM users WHERE state != 'disabled'")
    owners: list[int] = []
    second: list[int] = []
    for row in people.fetchall():
        if str(row["username"] or "").casefold() == seed.owner.casefold():
            owners.append(int(row["id"]))
        elif _first_word(row["name"]) in seed.viewer_first_names:
            second.append(int(row["id"]))
    first = _the_one(owners)
    if first is None:
        return False
    viewers = [first] + [i for i in (_the_one(second),) if i is not None]
    now = now_iso()
    with conn:
        slug = _free_slug(conn, seed.slug)
        if slug != seed.slug:
            log.warning(
                "board %r is taken by a public board: the private board %r is created as %r",
                seed.slug,
                seed.name,
                slug,
            )
        cur = conn.execute(
            "INSERT INTO boards (slug, name, created_at, private) VALUES (?, ?, ?, 1)",
            (slug, seed.name, now),
        )
        conn.executemany(
            "INSERT INTO board_viewers (board_id, user_id, created_at) VALUES (?, ?, ?)",
            [(cur.lastrowid, user_id, now) for user_id in viewers],
        )
    log.info("board %r created private for users %s", slug, viewers)
    return True


def _slug_or_suffixed(slug: str, base: str) -> bool:
    """`base` itself or `base-N` (the free-slug form `_free_slug` gives)."""
    return slug == base or (
        slug.startswith(f"{base}-")
        and slug[len(base) + 1 :].isascii()
        and slug[len(base) + 1 :].isdigit()
    )


def _private_board(conn: sqlite3.Connection, slug: str, seen: Seen) -> int:
    """The id of the private board `slug`: 404 as an unknown board outside `seen`, 400
    `bad_board` for a public one (it has no list)."""
    row = conn.execute("SELECT id, private FROM boards WHERE slug = ?", (slug,)).fetchone()
    if row is None or int(row["id"]) not in seen:
        raise not_found(f"board {slug[:40]!r}")
    if not row["private"]:
        raise bad_request(
            "bad_board", f"board {slug!r} is public: only a private board has viewers"
        )
    return int(row["id"])


def _viewers(conn: sqlite3.Connection, board_id: int, slug: str) -> dict[str, Any]:
    rows = conn.execute(
        "SELECT u.id, u.name, u.username FROM board_viewers v JOIN users u ON u.id = v.user_id "
        "WHERE v.board_id = ? ORDER BY casefold(u.name), u.id",
        (board_id,),
    ).fetchall()
    people = [{"id": int(r["id"]), "name": r["name"], "username": r["username"]} for r in rows]
    return {"board": slug, "viewers": people}


def _keep_holders(conn: sqlite3.Connection, board_id: int, wanted: list[int]) -> None:
    """TT-93: a viewer taken off the list while they hold an open task on the board would
    hold a task they cannot see: 400 `viewer_has_tasks` naming the tasks, until they are
    reassigned or closed (an admin always sees the board: never held back)."""
    rows = conn.execute(
        "SELECT v.user_id, u.name, u.role FROM board_viewers v JOIN users u ON u.id = v.user_id "
        "WHERE v.board_id = ? ORDER BY v.user_id",
        (board_id,),
    ).fetchall()
    for row in rows:
        if int(row["user_id"]) in wanted or row["role"] == "admin":
            continue
        held = [
            int(r[0])
            for r in conn.execute(
                "SELECT DISTINCT t.id FROM tasks t JOIN task_assignees ta ON ta.task_id = t.id "
                f"WHERE t.board_id = ? AND ta.user_id = ? AND {open_sql('t')} ORDER BY t.id",
                (board_id, int(row["user_id"])),
            )
        ]
        if held:
            ids = ", ".join(f"#{task_id}" for task_id in held)
            raise bad_request(
                "viewer_has_tasks",
                f"{row['name']} holds open tasks on this board ({ids}): reassign or close "
                "them first",
            )


def board_viewers(conn: sqlite3.Connection, slug: str, seen: Seen) -> dict[str, Any]:
    """`GET /api/boards/{slug}/viewers` (the admin): `{board, viewers: [{id, name,
    username}]}` by name."""
    return _viewers(conn, _private_board(conn, slug, seen), slug)


def set_board_viewers(
    conn: sqlite3.Connection, admin: User, slug: str, value: object, seen: Seen
) -> dict[str, Any]:
    """`PUT /api/boards/{slug}/viewers` (the admin): the whole list, `user_ids`, replaces
    the old one in one transaction; every id names a person who is not disabled, else 400
    `bad_request` and nothing changes. Answers as `board_viewers`."""
    if not isinstance(value, list) or not all(is_row_id(i) for i in value):
        raise bad_request("bad_request", "user_ids must be a list of user ids; [] is nobody")
    wanted: list[int] = list(dict.fromkeys(int(i) for i in value))
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        board_id = _private_board(conn, slug, seen)
        for user_id in wanted:
            found = conn.execute("SELECT state FROM users WHERE id = ?", (user_id,)).fetchone()
            if found is None or found["state"] == "disabled":
                raise bad_request("bad_request", f"user #{user_id} is not on the team")
        _keep_holders(conn, board_id, wanted)
        conn.execute("DELETE FROM board_viewers WHERE board_id = ?", (board_id,))
        now = now_iso()
        conn.executemany(
            "INSERT INTO board_viewers (board_id, user_id, added_by, created_at) "
            "VALUES (?, ?, ?, ?)",
            [(board_id, user_id, admin.id, now) for user_id in wanted],
        )
    log.info("board %s viewers set to %s by user #%d", slug, wanted, admin.id)
    return _viewers(conn, board_id, slug)


def list_boards(conn: sqlite3.Connection, seen: Seen) -> list[dict[str, Any]]:
    """`[{slug, name, private, open_count}]` in the boards' order (`position`, the admin's,
    then id), the boards in `seen` only (TT-93; a private board also `assignable`: the ids
    of its viewers and the admins, the people its tasks may go to; TT-104: a board that
    shows the team's load also `load: true`); open = not closed (TT-38a: its status does
    not close the task).

    Only top-level tasks count (TT-15): the number feeds the board's context
    line, which lists top-level rows, so subtasks are not counted.
    """
    rows = conn.execute(
        "SELECT b.slug, b.name, b.private, b.shows_load, (SELECT COUNT(*) FROM tasks t "
        f"WHERE t.board_id = b.id AND t.parent_id IS NULL AND {open_sql('t')}) AS open_count "
        f"FROM boards b WHERE {seen_sql('b.id', seen)} ORDER BY {BOARD_ORDER}"
    ).fetchall()
    boards: list[dict[str, Any]] = []
    for row in rows:
        board: dict[str, Any] = {
            "slug": row["slug"],
            "name": row["name"],
            "private": bool(row["private"]),
            "open_count": int(row["open_count"]),
        }
        if row["private"]:
            board["assignable"] = _assignable(conn, str(row["slug"]))
        if row["shows_load"]:
            board["load"] = True
        boards.append(board)
    return boards


def _assignable(conn: sqlite3.Connection, slug: str) -> list[int]:
    """A private board's viewers and the admins who are not disabled, by id."""
    rows = conn.execute(
        "SELECT v.user_id FROM board_viewers v JOIN boards b ON b.id = v.board_id "
        "WHERE b.slug = ? UNION SELECT id FROM users WHERE role = 'admin' AND state != 'disabled' "
        "ORDER BY 1",
        (slug,),
    ).fetchall()
    return [int(row[0]) for row in rows]


def create_board(
    conn: sqlite3.Connection, actor: User, raw_name: object, seen: Seen
) -> dict[str, str]:
    """Validate the name, derive the slug, insert. Returns `{slug, name}`.

    `bad_board` when the name is missing, too long, yields no slug, or a board in `seen`
    has that name (any case): an api token's `seen` holds no private board, so its answer
    never says a private board's name is taken (TT-106). A slug taken by any board is not
    a clash: the new board takes the first free `<slug>-2`, `<slug>-3` ...
    The check and the insert share one `BEGIN IMMEDIATE` transaction, so two
    admins racing on one name get one board and one `bad_board`.
    """
    name = _board_name(raw_name)
    slug = slugify(name)
    if not slug:
        raise bad_request(
            "bad_board", "board name needs Latin letters or digits: the slug is made from them"
        )
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        taken = conn.execute(
            f"SELECT slug FROM boards WHERE casefold(name) = ? AND {seen_sql('id', seen)}",
            (name.casefold(),),
        ).fetchone()
        if taken is not None:
            raise bad_request("bad_board", f"a board with this name exists: {taken['slug']}")
        slug = _free_slug(conn, slug)
        conn.execute(
            "INSERT INTO boards (slug, name, created_at) VALUES (?, ?, ?)",
            (slug, name, now_iso()),
        )
    log.info("board %r (%s) created by user #%d", name, slug, actor.id)
    return {"slug": slug, "name": name}


# --- TT-104: the admin arranges the boards ---------------------------------------------


def _free_slug(conn: sqlite3.Connection, slug: str) -> str:
    """`slug`, or `<slug>-2`, `<slug>-3` ... the first that no board carries."""
    candidate, n = slug, 1
    while conn.execute("SELECT 1 FROM boards WHERE slug = ?", (candidate,)).fetchone():
        n += 1
        candidate = f"{slug}-{n}"
    return candidate


def _board_name(raw: object) -> str:
    """A board's name: spaces folded, 1 to BOARD_NAME_MAX characters, else `bad_board`."""
    if not isinstance(raw, str) or not raw.strip():
        raise bad_request("bad_board", "board name is required")
    name = " ".join(raw.split())
    if len(name) > BOARD_NAME_MAX:
        raise bad_request("bad_board", f"board name is longer than {BOARD_NAME_MAX} characters")
    return name


def _seen_board(conn: sqlite3.Connection, slug: str, seen: Seen) -> sqlite3.Row:
    """The board `slug` as stored; 404 as an unknown board outside `seen`."""
    row = conn.execute(
        "SELECT id, slug, name, private, shows_load FROM boards WHERE slug = ?", (slug,)
    ).fetchone()
    if row is None or int(row["id"]) not in seen:
        raise not_found(f"board {slug[:40]!r}")
    return row


def _board_json(conn: sqlite3.Connection, slug: str, seen: Seen) -> dict[str, Any]:
    return next(board for board in list_boards(conn, seen) if board["slug"] == slug)


def update_board(
    conn: sqlite3.Connection, actor: User, slug: str, body: dict[str, Any], seen: Seen
) -> dict[str, Any]:
    """`PATCH /api/boards/{slug}` (an admin): any of `name` (the slug stays), `load` (a
    bool: the board shows the team's load), `after` (a board's slug, or null for the top;
    a slug outside `seen` or the board itself 400 `bad_request`). A name another board in
    `seen` has in any case is 400 `bad_board` (a token never hears of a private one).
    Every check runs before the first write; a move renumbers the boards 10, 20, 30 ...
    One `BEGIN IMMEDIATE`. Returns the board as `GET /api/boards` lists it."""
    check_fields(body, PATCH_FIELDS)
    if not body:
        raise bad_request("bad_request", "send name, load or after")
    name = _board_name(body["name"]) if "name" in body else None
    load = body.get("load")
    if "load" in body and not isinstance(load, bool):
        raise bad_request("bad_request", "load: true or false")
    after = body.get("after")
    if "after" in body and after is not None and not isinstance(after, str):
        raise bad_request("bad_request", "after: the slug of another board, or null for the top")
    done: list[str] = []
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        row = _seen_board(conn, slug, seen)
        board_id = int(row["id"])
        if name is not None and name != row["name"]:
            taken = conn.execute(
                "SELECT slug FROM boards WHERE casefold(name) = ? AND id != ? AND "
                + seen_sql("id", seen),
                (name.casefold(), board_id),
            ).fetchone()
            if taken is not None:
                raise bad_request("bad_board", f"a board with this name exists: {taken['slug']}")
        anchor: int | None = None
        if isinstance(after, str):
            other = conn.execute("SELECT id FROM boards WHERE slug = ?", (after,)).fetchone()
            if other is None or int(other["id"]) not in seen or int(other["id"]) == board_id:
                raise bad_request("bad_request", f"after: {after[:40]!r} is not another board")
            anchor = int(other["id"])
        if name is not None and name != row["name"]:
            conn.execute("UPDATE boards SET name = ? WHERE id = ?", (name, board_id))
            done.append(f"renamed to {name!r}")
        if isinstance(load, bool) and load != bool(row["shows_load"]):
            conn.execute("UPDATE boards SET shows_load = ? WHERE id = ?", (int(load), board_id))
            done.append("shows the load" if load else "no load")
        if "after" in body:
            ids = [
                int(r[0]) for r in conn.execute(f"SELECT id FROM boards b ORDER BY {BOARD_ORDER}")
            ]
            ids.remove(board_id)
            ids.insert(0 if anchor is None else ids.index(anchor) + 1, board_id)
            conn.executemany(
                "UPDATE boards SET position = ? WHERE id = ?",
                [(10 * (index + 1), bid) for index, bid in enumerate(ids)],
            )
            done.append("to the top" if anchor is None else f"after {after}")
        answer = _board_json(conn, str(row["slug"]), seen)
    log.info("board %s changed by user #%d: %s", slug, actor.id, "; ".join(done) or "nothing")
    return answer


def delete_board(conn: sqlite3.Connection, actor: User, slug: str, seen: Seen) -> dict[str, Any]:
    """`DELETE /api/boards/{slug}` (an admin): a board with no task at all (open, closed,
    subtasks). A private board stays (409 `board_private`: it is the instance's configured
    one); one that holds tasks is 409 `board_in_use` with `tasks: N`. Its viewers go with
    it. One `BEGIN IMMEDIATE`. Returns `{deleted: {slug, name}}`."""
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        row = _seen_board(conn, slug, seen)
        board_id = int(row["id"])
        if row["private"]:
            raise ApiError(409, "board_private", f"{row['name']} is a private board: it stays")
        held = int(
            conn.execute("SELECT COUNT(*) FROM tasks WHERE board_id = ?", (board_id,)).fetchone()[0]
        )
        if held:
            word = "task is" if held == 1 else "tasks are"
            raise ApiError(
                409,
                "board_in_use",
                f"{held} {word} on {row['name']} (open and closed): move or delete them first",
                extra={"tasks": held},
            )
        conn.execute("DELETE FROM board_viewers WHERE board_id = ?", (board_id,))
        conn.execute("DELETE FROM boards WHERE id = ?", (board_id,))
    log.info("board %r (%s) deleted by user #%d", row["name"], slug, actor.id)
    return {"deleted": {"slug": str(row["slug"]), "name": str(row["name"])}}
