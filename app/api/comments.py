"""Comments on a task: list and create (the guarantees live in app/comments.py, TT-42).

TT-20a: one `POST .../comments` takes JSON as before or multipart (`body` optional with
a file, plus `files`: app/api/attachments.py). It takes the `Request` and reads the body
itself, after `CurrentUser`: a declared JSON body would make FastAPI read the whole
request (a multipart one too) before the 401. The JSON path keeps FastAPI's rule and
words (the TT-20a review's T1): a body is JSON only when its type is `application/json`
or `application/*+json`; any other type, or none, is the 400 every JSON route answers.
"""

from __future__ import annotations

import email.message
import json
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool
from starlette.requests import ClientDisconnect

from app.api.attachments import check_length, is_multipart, post_comment_files
from app.api.tasks import IdempotencyKey, parse_task_id, write_response
from app.auth import CurrentUser, SeenBoards
from app.comments import add_comment, list_comments
from app.deps import Conn, DispatcherDep, SettingsDep, no_params
from app.errors import bad_request
from app.tasks import require_task

router = APIRouter(prefix="/api")


@router.get("/tasks/{task_id}/comments")
def get_comments(
    request: Request, _user: CurrentUser, seen: SeenBoards, conn: Conn, task_id: str
) -> dict[str, Any]:
    no_params(request)
    tid = parse_task_id(task_id)
    require_task(conn, tid, seen)
    return {"comments": list_comments(conn, tid)}


# FastAPI's words for a body that is not a JSON object (every other JSON route's 400).
NOT_AN_OBJECT = "Input should be a valid dictionary"


def is_json(content_type: str | None) -> bool:
    """FastAPI's rule for a JSON body: `application/json` or `application/*+json`
    (parameters such as `charset` aside); none at all is not JSON (its strict default)."""
    if not content_type:
        return False
    message = email.message.Message()
    message["content-type"] = content_type
    subtype = message.get_content_subtype()
    return message.get_content_maintype() == "application" and (
        subtype == "json" or subtype.endswith("+json")
    )


async def _json_object(request: Request) -> dict[str, Any]:
    """The JSON body as an object; otherwise the 400 `bad_request` FastAPI's own check
    answered before TT-20a, in its words: no body "Field required"; a body of another
    type (text/plain, a form) or of none, or JSON that is not an object, "Input should be
    a valid dictionary"; broken JSON "<position>: JSON decode error"."""
    check_length(request)
    try:
        raw = await request.body()
    except ClientDisconnect:
        raise bad_request("bad_request", "the request was cut off") from None
    if not raw:
        raise bad_request("bad_request", "Field required")
    if not is_json(request.headers.get("content-type")):
        raise bad_request("bad_request", NOT_AN_OBJECT)
    try:
        value = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise bad_request("bad_request", f"{exc.pos}: JSON decode error") from None
    except UnicodeDecodeError:
        raise bad_request("bad_request", "There was an error parsing the body") from None
    if not isinstance(value, dict):
        raise bad_request("bad_request", NOT_AN_OBJECT)
    return value


@router.post("/tasks/{task_id}/comments", status_code=201)
async def post_comment(
    request: Request,
    user: CurrentUser,
    seen: SeenBoards,
    conn: Conn,
    settings: SettingsDep,
    dispatcher: DispatcherDep,
    task_id: str,
    idempotency_key: IdempotencyKey = None,
) -> JSONResponse:
    tid = parse_task_id(task_id)
    if is_multipart(request):
        return await post_comment_files(
            request, user, conn, settings, dispatcher, tid, idempotency_key, seen
        )
    body = await _json_object(request)
    result = await run_in_threadpool(
        lambda: add_comment(
            conn,
            user,
            tid,
            body,
            idempotency_key=idempotency_key,
            dispatcher=dispatcher,
            seen=seen,
        )
    )
    return write_response(result)
