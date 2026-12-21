"""`GET /api/users` - the people a task can go to (for assignee pickers and `@username`
lookup), and the teammates who cannot be given one, with the reason.

TT-60: `users` lists the active people and the pending teammates (a username on the
allowlist, the bot not opened yet: `state: "pending"`); `unassignable` lists the other
teammates, a username on the allowlist (today: the ones who left), as `{id, name,
username, state, reason}`, so a client that resolves `@username` or a name answers why.
Nobody else is ever listed (review MF1): a stranger who wrote to the bot and waits for
an admin, or a row the import kept by name alone, is nobody to a member.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request

from app.auth import BootstrapReader
from app.deps import Conn, no_params
from app.users import list_assignable_users, list_unassignable_users, unassignable_reason

router = APIRouter(prefix="/api")


@router.get("/users")
def users(request: Request, _user: BootstrapReader, conn: Conn) -> dict[str, Any]:
    no_params(request)
    return {
        "users": [user.public() for user in list_assignable_users(conn)],
        "unassignable": [
            {
                "id": user.id,
                "name": user.name,
                "username": user.username,
                "state": user.state,
                "reason": unassignable_reason(user),
            }
            for user in list_unassignable_users(conn)
        ],
    }
