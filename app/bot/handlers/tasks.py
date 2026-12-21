"""/tasks: the reader's open tasks, one Open button per task (TT-39)."""

from __future__ import annotations

import sqlite3
from typing import Any

from app.boards import board_label, seen_sql, visible_board_ids
from app.bot import wizard
from app.bot.actions import Action, Ctx
from app.bot.handlers.common import login_offer, require_active
from app.bot.i18n import status_label
from app.bot.keyboards import BUTTON_TITLE_MAX, buttons_allowed
from app.events import task_link
from app.statuses import open_sql
from app.tasks import IS_ASSIGNEE_SQL, OWNS_SQL, TASK_ORDER
from app.users import User, get_user

TASKS_LIMIT = 20
ASKED_LIMIT = (
    10  # TT-39: the "You asked" section of /tasks (the message stays under Telegram's 4096)
)
# TT-39b, the owner's ruling (2026-09-24): the "You asked" section of /tasks is
# one entity too many, the requester role already exists (the "from Ann"
# marker, the site's Author column and "asked by" filter, `created_by_me=1` for
# agents). HIDDEN, the code kept: `True` brings the section back (its "more"
# link opens the site's I asked view, hidden too: app/static/js/views.js
# SHOW_ASKED_VIEW).
SHOW_ASKED_SECTION = False
TITLE_MAX_IN_LIST = 60
PARENT_MAX_IN_LIST = 30  # a subtask's line starts with its parent's title, shortened


def _one_line(text: str, limit: int) -> str:
    flat = " ".join(text.split())
    return flat if len(flat) <= limit else flat[: limit - 3].rstrip() + "..."


_TASK_LINE_SELECT = (
    "SELECT t.id, t.status, t.deadline, t.title, t.creator_id, b.name AS board, "
    "b.private AS board_private, "
    "p.title AS parent_title FROM tasks t "
    "JOIN boards b ON b.id = t.board_id LEFT JOIN tasks p ON p.id = t.parent_id "
)


def _people_names(conn: sqlite3.Connection) -> dict[int, str]:
    """Everyone's short name for a /tasks line (imported people included)."""
    rows = conn.execute("SELECT * FROM users").fetchall()
    return wizard.first_names(User.from_row(row) for row in rows)


def _assignee_ids(conn: sqlite3.Connection, task_ids: list[int]) -> dict[int, list[int]]:
    found: dict[int, list[int]] = {task_id: [] for task_id in task_ids}
    if not task_ids:
        return found
    marks = ",".join("?" * len(task_ids))
    rows = conn.execute(
        f"SELECT task_id, user_id FROM task_assignees WHERE task_id IN ({marks}) "
        "ORDER BY task_id, rowid",
        task_ids,
    ).fetchall()
    for row in rows:
        found[int(row["task_id"])].append(int(row["user_id"]))
    return found


def _task_line(ctx: Ctx, row: sqlite3.Row, *, board: bool, tail: str) -> str:
    """One task of /tasks: the title first (TT-39: Telegram turns "#19" into a
    hashtag search, so the id rides on the task's Open button), then the
    status, the deadline when there is one, and `tail` (who asked / who does it)."""
    title = _one_line(str(row["title"]), TITLE_MAX_IN_LIST)
    if row["parent_title"] is not None:  # a subtask (TT-15): "Parent > Subtask"
        title = f"{_one_line(str(row['parent_title']), PARENT_MAX_IN_LIST)} > {title}"
    shown = board_label(row["board"], row["board_private"])  # TT-93: the padlock
    parts = [f"[{shown}] {title}" if board else title]
    parts.append(status_label(ctx.lang, str(row["status"])))
    deadline = wizard.european_date(row["deadline"])
    if deadline:
        parts.append(deadline)
    if tail:
        parts.append(tail)
    return "  ·  ".join(parts)


# TT-38a: open = the task's status does not close it (Done and the team's closing ones).
_OPEN_MINE = f"{open_sql('t')} AND {OWNS_SQL}"
_OPEN_ASKED = f"{open_sql('t')} AND t.creator_id = ? AND NOT {IS_ASSIGNEE_SQL}"


def open_count(conn: sqlite3.Connection, user_id: int) -> int:
    """The person's open tasks on every board, subtasks included: the number /tasks
    heads its list with (and TT-60's greeting names). Their own (TT-77, `OWNS_SQL`): a
    parent where they hold an open piece counts as that piece, not twice."""
    seen = visible_board_ids(conn, get_user(conn, user_id), bearer=False)  # TT-93
    row = conn.execute(
        f"SELECT COUNT(*) FROM tasks t WHERE {_OPEN_MINE} AND {seen_sql('t.board_id', seen)}",
        (user_id,),
    )
    return int(row.fetchone()[0])


def _open_button(ctx: Ctx, row: sqlite3.Row) -> list[dict[str, Any]]:
    """A task's row of the inline keyboard: the notification's "Open task"
    deep link (TT-39, owner 2026-09-24), the id and a short title on it."""
    title = _one_line(str(row["title"]), BUTTON_TITLE_MAX)
    text = ctx.t("button.open_task_n", id=row["id"], title=title)
    return [{"text": text, "url": task_link(ctx.settings.public_url, int(row["id"]))}]


def cmd_tasks(ctx: Ctx, args: str) -> list[Action]:
    """The reader's open tasks on every board, each with who asked for it when
    that is someone else ("from Ann"), then (TT-39) "You asked": the open
    tasks the reader set for others, while SHOW_ASKED_SECTION is on (TT-39b:
    hidden, the owner's ruling). With an https PUBLIC_URL every task gets
    an Open button (one keyboard row per task) and the sign-in button stays
    last, once, for the site itself."""
    user, refusal = require_active(ctx)
    if user is None:
        return refusal
    on_seen = seen_sql("t.board_id", visible_board_ids(ctx.conn, user, bearer=False))  # TT-93
    where = f"{_OPEN_MINE} AND {on_seen}"
    total = open_count(ctx.conn, user.id)
    asked_where = f"{_OPEN_ASKED} AND {on_seen}"
    asked_total = 0  # TT-39b: the section is hidden unless SHOW_ASKED_SECTION
    if SHOW_ASKED_SECTION:
        asked_total = int(
            ctx.conn.execute(
                f"SELECT COUNT(*) FROM tasks t WHERE {asked_where}", (user.id, user.id)
            ).fetchone()[0]
        )
    suffix, markup = login_offer(ctx, user)
    if total == 0 and asked_total == 0:
        return [ctx.reply(ctx.t("tasks.empty") + suffix, reply_markup=markup)]
    names = _people_names(ctx.conn)
    buttons: list[list[dict[str, Any]]] = []
    lines: list[str] = []
    if total == 0:
        lines.append(ctx.t("tasks.empty"))
    else:
        boards = ctx.conn.execute(
            "SELECT DISTINCT b.name, b.private FROM tasks t JOIN boards b ON b.id = t.board_id "
            f"WHERE {where}",
            (user.id,),
        ).fetchall()
        rows = ctx.conn.execute(
            f"{_TASK_LINE_SELECT} WHERE {where} {TASK_ORDER} LIMIT ?",
            (user.id, TASKS_LIMIT),
        ).fetchall()
        # One board: say it once in the header. Several: each line starts with its board.
        one_board = len(boards) == 1
        if one_board:
            shown = board_label(boards[0]["name"], boards[0]["private"])
            lines.append(ctx.t("tasks.header_one", board=shown, total=total))
        else:
            lines.append(ctx.t("tasks.header", total=total))
        for row in rows:
            creator = int(row["creator_id"])
            tail = "" if creator == user.id else ctx.t("tasks.from", name=names.get(creator, "?"))
            lines.append(_task_line(ctx, row, board=not one_board, tail=tail))
            buttons.append(_open_button(ctx, row))
        if total > len(rows):
            lines.append(ctx.t("tasks.more", count=total - len(rows), url=ctx.settings.public_url))
    if asked_total:
        rows = ctx.conn.execute(
            f"{_TASK_LINE_SELECT} WHERE {asked_where} {TASK_ORDER} LIMIT ?",
            (user.id, user.id, ASKED_LIMIT),
        ).fetchall()
        people = _assignee_ids(ctx.conn, [int(row["id"]) for row in rows])
        lines.append("")
        lines.append(ctx.t("tasks.asked_header", total=asked_total))
        for row in rows:
            doers = [names.get(i, "?") for i in people[int(row["id"])]]
            tail = ", ".join(doers) or ctx.t("tasks.nobody")
            lines.append(_task_line(ctx, row, board=True, tail=tail))
            buttons.append(_open_button(ctx, row))
        if asked_total > len(rows):
            url = f"{ctx.settings.public_url.rstrip('/')}/?view=asked"
            lines.append(ctx.t("tasks.asked_more", count=asked_total - len(rows), url=url))
    if markup is not None and buttons_allowed(ctx.settings.public_url):
        markup = {"inline_keyboard": [*buttons, *markup["inline_keyboard"]]}
    return [ctx.reply("\n".join(lines) + suffix, reply_markup=markup)]
