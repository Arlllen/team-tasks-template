"""Tasks: list with filters, create, get (with subtasks, comments, events), the
events alone, patch (a move with `after`, TT-26), delete, and the manual order
of a task's subtasks.

The routes are thin (TT-42): the guarantees of a write (unknown fields, the
revision check, the Idempotency-Key, the notifications) live in the service
functions of app/tasks.py and app/comments.py, which every door calls.
"""

from __future__ import annotations

import re
from typing import Annotated, Any

from fastapi import APIRouter, Body, Header, Request, Response
from fastapi.responses import JSONResponse

from app import clock
from app.attachments import load_task_files
from app.auth import CurrentUser, SeenBoards, by_bearer
from app.comments import list_comments, list_events
from app.db import MAX_ROW_ID
from app.deps import Conn, DispatcherDep, no_params
from app.errors import ApiError, bad_request, not_found
from app.ordering import reorder_subtasks
from app.repeats import repeat_refs
from app.search import since_bound
from app.statuses import parse_status
from app.tasks import (
    IDS_MAX,
    ImpactChanged,
    ShownFamily,
    blocks_briefs,
    board_id_for,
    create_task,
    delete_task,
    list_subtasks,
    list_tasks,
    require_task,
    task_json,
    tasks_by_id,
    update_task,
)
from app.writes import WriteResult, check_params

router = APIRouter(prefix="/api")

_ID_RE = re.compile(r"[0-9]+")

JsonObject = Annotated[dict[str, Any], Body()]
IdempotencyKey = Annotated[str | None, Header(alias="Idempotency-Key")]
IfMatch = Annotated[str | None, Header(alias="If-Match")]

# The query parameters of GET /api/tasks (TT-42: any other is 400 `unknown_param`).
LIST_PARAMS: tuple[str, ...] = (
    "board",
    "status",
    "mine",
    "assignee",
    "involved",
    "created_by_me",
    "label",
    "q",
    "include_done",
    "only_done",
    "include_subtasks",
    "overdue",  # TT-77: the open tasks due before the team's day in Kyiv
    "created_since",  # TT-77: Kyiv days, inclusive
    "updated_since",
    "closed_since",
    "ids",  # TT-77: exactly these tasks, alone
    "blocked",  # TT-77: 1 the tasks waiting for an open task (blocked_by), 0 the others
)
REPLAYED_HEADER = "Idempotent-Replayed"
# TT-63: what the web's delete dialog showed would go (both or neither; any other is 400);
# TT-20a: `expected_files` next to the pair (optional, absent = not compared).
DELETE_PARAMS: tuple[str, ...] = ("expected_subtasks", "expected_comments", "expected_files")
PAIR_PARAMS: tuple[str, ...] = ("expected_subtasks", "expected_comments")
_COUNT_RE = re.compile(r"[0-9]{1,9}")


def parse_task_id(raw: str) -> int:
    """Path ids that are not an integer SQLite can hold simply do not exist (404)."""
    if _ID_RE.fullmatch(raw) and len(raw) <= 19:
        value = int(raw)
        if value <= MAX_ROW_ID:
            return value
    raise not_found(f"task {raw[:40]!r}")


def write_response(result: WriteResult) -> JSONResponse:
    """A service write's answer as it was built inside its transaction; a replayed
    create also says so in `Idempotent-Replayed: true`."""
    headers = {REPLAYED_HEADER: "true"} if result.replayed else None
    return JSONResponse(result.body, status_code=result.status, headers=headers)


def _flag(name: str, value: str | None) -> bool:
    if value is None or not value.strip():
        return False
    lowered = value.strip().lower()
    if lowered in ("1", "true"):
        return True
    if lowered in ("0", "false"):
        return False
    raise bad_request("bad_request", f"{name} must be 0 or 1")


_IDS_ITEM = re.compile(r"[0-9]{1,19}")


def parse_ids(raw: str) -> list[int]:
    """`ids=961,962` (TT-77): task ids separated by commas, at most IDS_MAX, else 400
    `bad_request`."""
    ids: list[int] = []
    for part in raw.split(","):
        item = part.strip()
        if not _IDS_ITEM.fullmatch(item) or not 0 < int(item) <= MAX_ROW_ID:
            raise bad_request("bad_request", "ids must be task ids separated by commas")
        ids.append(int(item))
    if len(ids) > IDS_MAX:
        raise bad_request("bad_request", f"ids names at most {IDS_MAX} tasks")
    return ids


def _tristate(name: str, value: str | None) -> bool | None:
    """A 0/1 filter whose absence means "either" (TT-77: `blocked`)."""
    return _flag(name, value) if value is not None and value.strip() else None


def _since(name: str, value: str | None) -> str | None:
    return since_bound(name, value) if value and value.strip() else None


@router.get("/tasks")
def get_tasks(
    request: Request,
    user: CurrentUser,
    seen: SeenBoards,
    conn: Conn,
    board: str | None = None,
    status: str | None = None,
    mine: str | None = None,
    assignee: str | None = None,
    involved: str | None = None,
    created_by_me: str | None = None,
    label: str | None = None,
    q: str | None = None,
    include_done: str | None = None,
    only_done: str | None = None,
    include_subtasks: str | None = None,
    overdue: str | None = None,
    created_since: str | None = None,
    updated_since: str | None = None,
    closed_since: str | None = None,
    ids: str | None = None,
    blocked: str | None = None,
) -> dict[str, Any]:
    check_params([name for name, _ in request.query_params.multi_items()], LIST_PARAMS)
    if ids and ids.strip():
        # TT-77, the batch read: exactly these tasks in the order given, and the ids that
        # name no task; no filter beside it.
        if any(name != "ids" and value.strip() for name, value in request.query_params.items()):
            raise bad_request("bad_request", "ids lists exactly those tasks: send no other filter")
        wanted = parse_ids(ids)
        tasks = tasks_by_id(conn, wanted, seen)
        found = {task["id"] for task in tasks}
        return {"tasks": tasks, "missing": [i for i in dict.fromkeys(wanted) if i not in found]}
    # TT-36: `mine=1` is the dashboard's My tasks: my tasks (as `assignee=me`) and
    # the frame of my subtasks, marked `context: true` (docs/API.md, My tasks). It
    # names the person itself, so it takes no other person filter.
    with_context = _flag("mine", mine)
    named = (assignee and assignee.strip()) or (involved and involved.strip())
    if with_context and (named or _flag("created_by_me", created_by_me)):
        raise bad_request(
            "bad_request",
            "mine=1 is the caller's own list: send no assignee, involved or created_by_me",
        )
    # No board (or a blank one) = every board.
    board_id = board_id_for(conn, board, seen) if board and board.strip() else None
    status_filter = parse_status(conn, status) if status and status.strip() else None
    assignee_id: int | None = user.id if with_context else None
    if assignee and assignee.strip():
        who = assignee.strip()
        if who.lower() == "me":
            assignee_id = user.id
        elif _ID_RE.fullmatch(who) and len(who) <= 19 and int(who) <= MAX_ROW_ID:
            assignee_id = int(who)
        else:
            raise bad_request("unknown_assignee", "assignee must be 'me' or a user id")
    involved_id: int | None = None
    if involved and involved.strip():
        if involved.strip().lower() != "me":
            raise bad_request("bad_request", "involved must be 'me'")
        involved_id = user.id
    tasks = list_tasks(
        conn,
        board_id=board_id,
        status=status_filter,
        assignee_id=assignee_id,
        involved_id=involved_id,
        # TT-39: the "I asked" view, every task the reader created, on every board.
        creator_id=user.id if _flag("created_by_me", created_by_me) else None,
        label=label if label and label.strip() else None,
        q=q if q and q.strip() else None,
        include_done=_flag("include_done", include_done),
        only_done=_flag("only_done", only_done),
        include_subtasks=_flag("include_subtasks", include_subtasks),
        with_context=with_context,
        overdue_before=clock.team_today().isoformat() if _flag("overdue", overdue) else None,
        created_since=_since("created_since", created_since),
        updated_since=_since("updated_since", updated_since),
        closed_since=_since("closed_since", closed_since),
        blocked=_tristate("blocked", blocked),
        seen=seen,
    )
    return {"tasks": tasks}


@router.post("/tasks", status_code=201)
def post_task(
    request: Request,
    user: CurrentUser,
    seen: SeenBoards,
    conn: Conn,
    dispatcher: DispatcherDep,
    body: JsonObject,
    idempotency_key: IdempotencyKey = None,
) -> JSONResponse:
    result = create_task(
        conn,
        user,
        body,
        idempotency_key=idempotency_key,
        dispatcher=dispatcher,
        bearer=by_bearer(request),  # TT-88: an agent names the people and the date
        seen=seen,
    )
    return write_response(result)


@router.get("/tasks/{task_id}")
def get_task(
    request: Request, _user: CurrentUser, seen: SeenBoards, conn: Conn, task_id: str
) -> dict[str, Any]:
    no_params(request)
    tid = parse_task_id(task_id)
    task = task_json(conn, require_task(conn, tid, seen))
    # TT-75: the task this one repeats and its next repeat, each only while it exists
    task.update(repeat_refs(conn, tid))
    task["blocks"] = blocks_briefs(conn, tid)  # TT-77: the tasks that wait for this one
    task["subtasks"] = list_subtasks(conn, tid)
    # TT-20a: the task-level files; each comment carries its own
    task["attachments"] = load_task_files(conn, [tid])[tid]
    task["comments"] = list_comments(conn, tid)
    task["events"] = list_events(conn, tid)
    return task


@router.get("/tasks/{task_id}/events")
def get_task_events(
    request: Request, _user: CurrentUser, seen: SeenBoards, conn: Conn, task_id: str
) -> dict[str, Any]:
    """The task's history alone (TT-42: an `updated` event that changed the
    description carries the previous text)."""
    no_params(request)
    tid = parse_task_id(task_id)
    require_task(conn, tid, seen)
    return {"events": list_events(conn, tid)}


@router.patch("/tasks/{task_id}")
def patch_task(
    user: CurrentUser,
    seen: SeenBoards,
    conn: Conn,
    dispatcher: DispatcherDep,
    task_id: str,
    body: JsonObject,
    if_match: IfMatch = None,
) -> JSONResponse:
    tid = parse_task_id(task_id)
    result = update_task(conn, user, tid, body, if_match=if_match, dispatcher=dispatcher, seen=seen)
    return write_response(result)


def shown_family(request: Request) -> ShownFamily | None:
    """TT-63: `?expected_subtasks=N&expected_comments=M`, what the confirmation showed would
    go with the task, or None without them (old clients, a CLI of a kit before 17: the
    delete as before);
    TT-20a: `&expected_files=K` next to the pair (absent: the files are not compared).
    Any other parameter is 400 `unknown_param`, a repeated one, one of the two alone,
    `expected_files` without the pair or a value that is not a whole number 400
    `bad_request`."""
    check_params([name for name, _ in request.query_params.multi_items()], DELETE_PARAMS)
    given = {name: request.query_params.get(name) for name in DELETE_PARAMS}
    pair = [given[name] for name in PAIR_PARAMS]
    if all(value is None for value in given.values()):
        return None
    if any(value is None for value in pair):
        raise bad_request(
            "bad_request",
            "expected_subtasks and expected_comments go together: send both"
            + (" (expected_files goes with them)" if given["expected_files"] is not None else ""),
        )
    counts: dict[str, int] = {}
    for name, value in given.items():
        if value is None:
            continue
        if not _COUNT_RE.fullmatch(value):
            raise bad_request("bad_request", f"{name} must be a whole number (0 or more)")
        counts[name] = int(value)
    return ShownFamily(
        subtasks=counts["expected_subtasks"],
        comments=counts["expected_comments"],
        files=counts.get("expected_files"),
    )


def _plural(n: int, noun: str) -> str:
    return f"{n} {noun}{'' if n == 1 else 's'}"


def confirm_stale(changed: ImpactChanged, shown: ShownFamily) -> ApiError:
    """409 `confirm_stale` (TT-63): the family is not what the confirmation showed, nothing
    was deleted; `goes_with_it` is what a delete would take now (and the open tasks it would
    unblock, `waiting`), for the client to ask again."""
    now = changed.now
    moved = [
        f"{what} {before} -> {after}"
        for what, before, after in (
            ("subtasks", shown.subtasks, now.subtasks),
            ("comments", shown.comments, now.comments),
            ("files", shown.files, now.files),
        )
        if before is not None and before != after
    ]
    message = (
        f"task #{changed.task_id} changed since the confirmation ({', '.join(moved)}): nothing "
        f"was deleted; now {_plural(now.subtasks, 'subtask')}, "
        f"{_plural(now.comments, 'comment')} and {_plural(now.files, 'file')} would go with "
        "it. Ask the person again and send the new numbers."
    )
    goes: dict[str, Any] = {"subtasks": now.subtasks, "comments": now.comments, "files": now.files}
    if now.waiting:  # TT-95: the open tasks the delete would unblock
        goes["waiting"] = [{"id": item["id"], "title": item["title"]} for item in now.waiting]
    return ApiError(409, "confirm_stale", message, extra={"goes_with_it": goes})


@router.delete("/tasks/{task_id}", status_code=204)
def delete_task_route(
    user: CurrentUser, seen: SeenBoards, conn: Conn, request: Request, task_id: str
) -> Response:
    """The delete (docs/API.md); TT-63: with the numbers the confirmation showed, a family
    that changed since is 409 `confirm_stale` and nothing is deleted."""
    shown = shown_family(request)
    try:
        delete_task(conn, user, parse_task_id(task_id), expected=shown, seen=seen)
    except ImpactChanged as changed:
        assert shown is not None  # only a comparison raises it
        raise confirm_stale(changed, shown) from None
    return Response(status_code=204)


@router.put("/tasks/{task_id}/order")
def put_subtask_order(
    _user: CurrentUser, seen: SeenBoards, conn: Conn, task_id: str, body: JsonObject
) -> dict[str, list[int]]:
    """The order of the task's subtasks; any active user; no event, no notification."""
    return {"ids": reorder_subtasks(conn, parse_task_id(task_id), body, seen)}
