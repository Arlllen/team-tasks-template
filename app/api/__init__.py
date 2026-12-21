"""HTTP routers of the v1 contract (docs/API.md)."""

from fastapi import APIRouter

from app.api import (
    admin,
    attachments,
    avatars,
    boards,
    comments,
    export,
    health,
    kit,
    load,
    me,
    search,
    statuses,
    tasks,
    team,
    users,
)

ROUTERS: tuple[APIRouter, ...] = (
    health.router,
    avatars.router,
    me.router,
    kit.router,
    kit.bootstrap_router,  # TT-62: GET /agent-kit/bootstrap.mjs, public
    users.router,
    boards.router,
    statuses.router,  # TT-38a: the statuses (GET / POST for everyone, PATCH / DELETE admin)
    team.router,  # TT-107: the team page (an admin)
    tasks.router,
    load.router,
    search.router,  # TT-21: GET /api/search, GET /api/tasks/{id}/links
    comments.router,
    attachments.router,  # TT-20a: the uploads, GET /files/{id}, the delete, the storage
    export.router,
    admin.router,
)
