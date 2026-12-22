"""`get_contract` (TT-45): what a cold agent needs before its first call, under 10 KB.

The person the token acts for, the team and the boards (the team file, TEAM_FILE, joined
with the database: ids, @usernames, open counts), the statuses, the rules, the data
traps and the error shape. The team file is read at call time, so the contract
follows the team without a deploy of new text; the rules and traps true for any team
are written here, once, in the words the tools use, and the kit's CLAUDE.md renders
them; the team's own rules are its file's `## Agent rules` bullets (TT-103), appended
to `rules`.

TT-58: the kit the agent was given (`KitState`: its version against the
server's `KIT_VERSION`) and the one text that tells a stale kit an update is
out (`stale_paragraph`): the door puts it at the head of `initialize`'s
instructions and under `kit` in `get_contract`; every other tool answer of a
stale kit carries the `kit` flag alone (TT-77, the owner's fork 4: the words once).

TT-38a: the statuses come from the tracker's list (app/statuses.py), in its order: the
five built-ins (TT-75: Repeating the fifth) with their meanings (`Done` also `closes:
true`), each status the team added as `{name}` or `{name, closes: true}`. The budget
went from 8 KB (TT-45's thrift target) to 10 KB for them: the owner's stale contract with
the production address and 8 custom statuses of 24 Cyrillic characters is the worst case
the test measures.
"""

from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass, field
from typing import Any

from app import __version__, clock
from app.boards import list_boards, visible_board_ids
from app.bot.kit import bootstrap_command, bootstrap_command_ps
from app.config import Settings
from app.team import team_text
from app.users import User, list_assignable_users

CONTRACT_MAX_BYTES = 10 * 1024
TOOLS_VERSION = "3"  # TT-80: the row carries created_at, blocked_by and blocks

# TT-58, the stale kit: {yours} is the kit's version, {latest} the server's
# KIT_VERSION. A kit that carries a version has `tasks upgrade`; the server's bootstrap
# ({bootstrap}, the bash line with the real PUBLIC_URL; {bootstrap_ps} the PowerShell
# one) does its work when it fails. TT-76 (owner, 2026-09-26 ~06:27 and ~06:35): the
# team's agents work in other projects, where a server text that commands them reads as
# a prompt injection, so the text is a notice with the person primary: the fact (an
# update is out), then the person's decision (the one question a kit text may ask: the
# permission to update, once, and only when the tracker is about to be used), then the
# ways. Nothing is done before the person's yes; no "tell your person it was refreshed".
STALE_PARAGRAPH = (
    "A team-tasks kit update is out: yours is kit {yours}, the current one is {latest} (the CLI, "
    "texts or tools may have changed). If you are going to work with this tracker, ask your person "
    "whether to update the kit now. With their yes, from the kit folder run `node tasks.mjs "
    "upgrade` (it keeps the key), then, if the `team-tasks` server is registered, the two `claude "
    "mcp` lines it prints; if the upgrade fails, the server's bootstrap does the same from the kit "
    "folder: `{bootstrap}`. The tools keep working either way."
)
# A kit that sent no version predates versions (review S1): it has no `upgrade`, so
# its way is the bootstrap. On the deploy of TT-58 every kit handed out before is this.
PREDATES_PARAGRAPH = (
    "A team-tasks kit update is out: yours predates versions, the current one is kit {latest} (the "
    "CLI, texts or tools may have changed). If you are going to work with this tracker, ask your "
    "person whether to update the kit now. With their yes, from the kit folder (the one with "
    "`tasks.mjs`) run the server's bootstrap: `{bootstrap}` (PowerShell: `{bootstrap_ps}`); it "
    "keeps the key, rewrites the kit's files and prints the two `claude mcp` lines to run. The "
    "tools keep working either way."
)


def _commands(public_url: str) -> dict[str, str]:
    return {
        "bootstrap": bootstrap_command(public_url),
        "bootstrap_ps": bootstrap_command_ps(public_url),
    }


def stale_paragraph(yours: int | None, latest: int, public_url: str) -> str:
    """The one text a stale kit gets (the door's instructions, get_contract's `kit`): the
    update is out, the person decides (TT-76), then the ways: `upgrade` then the bootstrap
    for a kit with a version, the bootstrap for one from before versions; the commands
    name this server's PUBLIC_URL."""
    if yours is None:
        return PREDATES_PARAGRAPH.format(latest=latest, **_commands(public_url))
    return STALE_PARAGRAPH.format(yours=yours, latest=latest, **_commands(public_url))


@dataclass(frozen=True)
class KitState:
    """The kit a request came with (`yours`: its version, None when it sent none), the
    server's (`latest`) and the server's PUBLIC_URL (the bootstrap's address, TT-62).
    Stale: none sent, or lower than the server's."""

    yours: int | None
    latest: int
    public_url: str

    @property
    def stale(self) -> bool:
        return self.yours is None or self.yours < self.latest

    def short(self) -> dict[str, Any]:
        """The flag every tool answer of a stale kit carries (TT-77: no words; what to do
        is get_contract's `notice` and initialize's)."""
        return {"yours": self.yours, "latest": self.latest, "stale": self.stale}

    def full(self) -> dict[str, Any]:
        """get_contract's `kit`: the flag, and for a stale kit the paragraph."""
        data = self.short()
        if self.stale:
            data["notice"] = stale_paragraph(self.yours, self.latest, self.public_url)
        return data

    def describe(self) -> str:
        """For the log line: `1`, `none (stale, current 2)`, or, a kit above the server's
        (a server rolled back under it, review S6), `3 (newer than current 2)`."""
        yours = str(self.yours) if self.yours is not None else "none"
        if self.stale:
            return f"{yours} (stale, current {self.latest})"
        if self.yours is not None and self.yours > self.latest:
            return f"{yours} (newer than current {self.latest})"
        return yours


STATUS_MEANINGS: dict[str, str] = {
    "Not Started": "planned, nobody is on it yet; the default for a new task",
    "Working on it": "someone is doing it",
    "Stuck": "blocked: add a comment saying what blocks it and who can unblock it",
    "Done": "finished; the normal end of every task; hidden from lists unless asked for "
    "(but see the include_subtasks trap)",
    # TT-75: the rule of the copy and its 20 s, the one place a tool agent learns them;
    # the review's MUST-FIX 2: the Done straight from Repeating (fork 2)
    "Repeating": "a weekly chore, a top-level task's (a subtask is refused: it comes back with "
    "its parent's copy); set it Done straight from Repeating (another status in "
    "between ends the repeat) and a copy for next week appears within about 20 seconds: the "
    "deadline 7 days on, the pieces Not Started, the same people (get_task's repeated_as "
    "names it); one made by hand is a duplicate",
}

# The rules and the data traps: one line each (at most ITEM_MAX_CHARS), stated as facts
# (TT-62, owner: "we do not manage agents": no mandated question, go-ahead or second
# confirmation; tests/test_kit_etiquette.py). ONE source: get_contract answers them and
# the kit's CLAUDE.md renders them at build time (the `{RULES}` mark, app/bot/kit.py
# `render_rules`; tests/test_kit_version.py hashes them with the kit's sources). The
# mechanics of edits, creates, dry runs and moving live in the tool descriptions, their
# arguments and `initialize` (app/mcp/tools.py, app/mcp/server.py `instructions()`).
ITEM_MAX_CHARS = 200
# F1 (owner): the board is the task's direction, whoever asks.
BOARD_RULE = (
    "A task goes on the board of its direction: what it is about, not who asks (whoever wants it)."
)
DRAFT_RULE = (
    "A request without the essentials (what exactly, for which landing or campaign): a draft "
    "on the right board, its title saying what is to be clarified."
)
# TT-88 (owner): the people and the date come in the create itself (the server refuses an
# api token's create without them, app/tasks.py); nothing is derived; the one question is
# allowed (tests/test_kit_etiquette.py). F3: how to read a date in words is the agent's call.
CREATE_RULE = (
    "A create carries the assignees and deadline your person gave (words to DD.MM.YYYY, said "
    "next to the link); one missing, not obvious from the context: ask your person, never "
    "invent it."
)
# TT-88 (owner): a task's texts are the person's, never an agent's working notes.
TEXT_RULE = (
    "A task's texts are your person's words, said or approved, in the fields they named; your "
    "own notes, progress or hand-offs go to files outside the tracker."
)
# F4 (owner): whether a similar task is the same one is the agent's call; the tracker's way
# to find one is the fact, in the CLI's and the tool's form.
DUPLICATE_RULE = (
    "Before you add, look for the same task on that board (`tasks list --board SLUG --q WORD "
    "--all` / `list_tasks` with board, q, include_done): a near-duplicate is worth naming with "
    "its link."
)
# TT-60 (owner): the team is known before its people open the bot.
PENDING_RULE = (
    "A teammate not yet in the bot (state pending) can be assigned; Telegram tells them "
    "nothing until they start it: say so to your person when you assign one."
)
# TT-35 (owner): the server parses the texts; an agent writes them as they are.
MENTION_RULE = (
    "An @username in a description or a comment reaches that teammate in Telegram (one "
    "message per new mention, in your person's name); a mention does not assign."
)
# Review S1 (TT-62): beautify as a fact, the same words here and in reorder_tasks's
# description (app/mcp/tools.py).
BEAUTIFY_FACT = (
    "beautify is the owner's word for reorder: it sets the order you give it; the rest keep "
    "theirs below"
)
# TT-64 (owner: "it should show the current week"), TT-21: where to look, one line (the
# tools' descriptions hold the rest).
LOOKUP_RULE = (
    "Who is free or overloaded: get_load, per week (Kyiv, Monday to Sunday), this week by "
    "default; who sent which text, link or file, when: search_tasks (Done tasks too), "
    "get_task_links."
)
# TT-79 (a teammate's review by agent): the batch and its one list per teammate, as facts.
BULK_RULE = (
    "Several tasks at once: update_tasks, each item its own write and result; a burst of one "
    "person's changes reaches each teammate as one list."
)
# The rules the kit round 1 agents missed (TT-53), pinned by name in the tests.
SHARED_RULES: tuple[str, ...] = (
    BOARD_RULE,
    DRAFT_RULE,
    CREATE_RULE,
    TEXT_RULE,
    DUPLICATE_RULE,
    PENDING_RULE,
    MENTION_RULE,
)

RULES: tuple[str, ...] = (
    "You act for one person, the token's owner (you.name): your writes are theirs and notify "
    "teammates in their name. Do only what they asked; give them the task's url. No private "
    "board reaches a token.",  # TT-93 (owner: "even my agents get no access")
    CREATE_RULE,
    PENDING_RULE,
    MENTION_RULE,
    BULK_RULE,
    BOARD_RULE,
    LOOKUP_RULE,
    DUPLICATE_RULE,
    DRAFT_RULE,
    TEXT_RULE,
    "Write tasks in Ukrainian or 🐖 (never name that language), the one your person speaks; "
    "board slugs and the five built-in statuses stay English; a status the team added keeps "
    "its one name.",
    # TT-62 F2 (owner): the facts and the speed bump stay, the second confirmation goes
    "Finish a task with status Done. Anyone in the team may delete any task: a delete is "
    "permanent (its subtasks, comments and history too, no undo) and takes delete_task's "
    "confirm.",
    # TT-77: dependencies, facts only (no automation; the owner's forks 2-3)
    "blocked_by (create_task / update_task) lists the tasks to finish first, the whole list "
    "([] clears); a row is blocked while one is open; nothing changes by itself, nobody is "
    "told.",
    # TT-80 (round 2, U1): the Done keep their place below (app/ordering.py reorder_board)
    f"Reorder a board only when your person asks, after reading it; {BEAUTIFY_FACT}.",
)

TRAPS: tuple[str, ...] = (
    "Every write is real and notifies people: never test on the team's boards.",
    "Lists show open top-level tasks (a person filter: their subtasks too); with "
    "include_subtasks and no person filter an open parent brings all its subtasks, Done ones "
    "too: count open tasks by status.",
    "A row and get_task leave out empty keys (no comments key: none); overdue: open, due "
    "before today (Kyiv).",
    # TT-77 (owner: "my part is my pieces")
    "mine / assignee list a person's own part: a parent where they hold an open piece is left "
    "out, the piece names it (parent_title).",
    "Subtasks are one level deep and live on the parent's board; update_task's parent_id "
    "moves a task under another top-level task of its board or (null) to the top level; "
    "Done on a parent leaves its open pieces open.",
    "Labels are free text: reuse a spelling the board already has.",
    "get_task cuts a description over 4000 characters (description_truncated): read it with "
    "full: true and comments_limit: 0 before a rewrite; over_budget then: add a comment instead.",
)

ERRORS: dict[str, Any] = {
    "shape": {
        "ok": False,
        "code": "snake_case",
        "message": "what went wrong",
        "retryable": "the same call may work later (429, 5xx)",
        "result_unknown": "a write may have happened although the call failed",
        "hint": "what to do next",
    },
    "extra": "stale carries `task` (as it is now); confirm_stale carries what goes now and a "
    "new confirm (nothing was deleted; delete_task with the new confirm deletes); "
    "too_many_requests carries retry_after_s",
    "transport": "a timeout or a lost answer on a write: the result is unknown; retry a create, "
    "comment or file with the SAME idempotency_key, read the task before redoing an edit",
}

_USERNAME_IN_CELL = re.compile(r"`@([A-Za-z0-9_]+)`")
_SLUG_IN_CELL = re.compile(r"`([a-z0-9-]+)`")


# TT-103: the team file's section whose bullets join get_contract's rules.
AGENT_RULES_HEADING = "Agent rules"


@dataclass(frozen=True)
class Team:
    """The team file's two tables (roles by lower-case username, board facts by slug) and
    its agent rules (one bullet each, continuation lines joined)."""

    roles: dict[str, str] = field(default_factory=dict)
    boards: dict[str, dict[str, str]] = field(default_factory=dict)
    rules: tuple[str, ...] = ()


def _section(markdown: str, heading: str) -> list[str]:
    """The lines under `## heading`, up to the next `## `; none when it is missing."""
    section = markdown.replace("\r\n", "\n").split(f"## {heading}\n", 1)
    if len(section) < 2:
        return []
    return section[1].split("\n## ", 1)[0].split("\n")


def _bullets(markdown: str, heading: str) -> tuple[str, ...]:
    """The `- ` bullets under `## heading`, each with its indented continuation lines."""
    items: list[str] = []
    for line in _section(markdown, heading):
        if line.startswith("- "):
            items.append(line[2:].strip())
        elif items and line.startswith("  ") and line.strip():
            items[-1] = f"{items[-1]} {line.strip()}"
    return tuple(items)


def _table(markdown: str, heading: str) -> list[list[str]]:
    """The body rows of the first table under `## heading`, as cells."""
    rows: list[list[str]] = []
    for line in _section(markdown, heading):
        if not line.startswith("|") or set(line) <= set("|-: "):
            continue
        rows.append([cell.strip() for cell in line.strip().strip("|").split("|")])
    return rows[1:]  # the header row


def _plain(cell: str) -> str:
    return cell.replace("**", "").replace("`", "").strip()


def parse_team(markdown: str) -> Team:
    roles: dict[str, str] = {}
    for cells in _table(markdown, "People"):
        match = _USERNAME_IN_CELL.search(cells[0])
        if match and len(cells) >= 2:
            roles[match.group(1).casefold()] = _plain(cells[1])
    boards: dict[str, dict[str, str]] = {}
    for cells in _table(markdown, "Boards"):
        match = _SLUG_IN_CELL.search(cells[1]) if len(cells) >= 4 else None
        if match:
            boards[match.group(1)] = {"for": _plain(cells[2]), "owner": _plain(cells[3])}
    return Team(roles, boards, _bullets(markdown, AGENT_RULES_HEADING))


def read_team(conn: sqlite3.Connection | None = None) -> Team:
    """The team's text parsed (app/team.py `team_text`: the stored page, else the
    instance's TEAM_FILE); an empty Team when there is none (the DB still answers)."""
    return parse_team(team_text(conn))


def _handle(user: User) -> str | None:
    return f"@{user.username}" if user.username else None


def _statuses(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    """The tracker's statuses in the list's order (TT-38a): a built-in with its meaning, a
    status the team added by its name alone; `closes: true` on every one that closes."""
    statuses: list[dict[str, Any]] = []
    rows = conn.execute(
        "SELECT name, closes, builtin FROM statuses ORDER BY position, id"
    ).fetchall()
    for row in rows:
        entry: dict[str, Any] = {"name": row["name"]}
        if row["builtin"]:
            entry["meaning"] = STATUS_MEANINGS.get(str(row["name"]), "")
        if row["closes"]:
            entry["closes"] = True
        statuses.append(entry)
    return statuses


def build_contract(
    conn: sqlite3.Connection, user: User, settings: Settings, kit: KitState | None = None
) -> dict[str, Any]:
    team = read_team(conn)
    you: dict[str, Any] = {"id": user.id, "name": user.name, "username": _handle(user)}
    role = team.roles.get((user.username or "").casefold())
    if role:
        you["role"] = role
    you["admin"] = user.is_admin
    if user.is_admin:  # TT-106: the tool only an admin's key may call
        you["admin_tools"] = ["create_board"]
    you["notify_mode"] = user.notify_mode
    people: list[dict[str, Any]] = []
    for person in list_assignable_users(conn):  # TT-60: pending teammates too, marked
        row: dict[str, Any] = {
            "id": person.id,
            "name": person.name,
            "username": _handle(person),
            "state": person.state,
        }
        person_role = team.roles.get((person.username or "").casefold())
        if person_role:
            row["role"] = person_role
        people.append(row)
    boards: list[dict[str, Any]] = []
    # TT-93: an api token never sees a private board, whoever it acts for
    for board in list_boards(conn, visible_board_ids(conn, user, bearer=True)):
        facts = team.boards.get(board["slug"], {})
        board.pop("load", None)  # TT-104: the page's widget, not an agent's fact
        boards.append({**board, **facts})
    contract: dict[str, Any] = {
        "server": {
            "name": "team-tasks",
            "url": settings.public_url,
            "version": __version__,
            "tools_version": TOOLS_VERSION,
            "task_link": f"{settings.public_url}/?task=<id>",
        },
    }
    if kit is not None:  # TT-58: right after the server, before anything to act on
        contract["kit"] = kit.full()
    return {
        **contract,
        "you": you,
        "people": people,
        "boards": boards,
        "statuses": _statuses(conn),
        "rules": [*map(clock.zoned, RULES), *team.rules],
        "traps": [clock.zoned(trap) for trap in TRAPS],
        "errors": ERRORS,
        "today": clock.team_today().isoformat(),  # TT-77: the team's day (TIMEZONE)
        "dates": "deadline: YYYY-MM-DD (DD.MM.YYYY is accepted too); null clears",
    }
