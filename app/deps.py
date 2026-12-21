"""Request-scoped dependencies: settings, a DB connection, the notifier, the dispatcher."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from typing import Annotated

from fastapi import BackgroundTasks, Depends, Request

from app.config import Settings
from app.db import connect
from app.events import Notifier
from app.writes import Dispatcher, check_params


def get_settings(request: Request) -> Settings:
    settings = request.app.state.settings
    assert isinstance(settings, Settings)
    return settings


def get_notifier(request: Request) -> Notifier:
    notifier: Notifier = request.app.state.notifier
    return notifier


def get_conn(request: Request) -> Iterator[sqlite3.Connection]:
    conn = connect(get_settings(request).db_path)
    try:
        yield conn
    finally:
        conn.close()


def no_params(request: Request) -> None:
    """A list endpoint that takes no query parameter: any is 400 `unknown_param` (TT-42).
    Called in the handler, so a caller who is not signed in still gets its 401 first."""
    check_params([name for name, _ in request.query_params.multi_items()], ())


def get_dispatcher(request: Request, background: BackgroundTasks) -> Dispatcher:
    """A write's notifications go out after the response (a BackgroundTask), TT-42."""
    settings = get_settings(request)
    return Dispatcher(
        settings.db_path, get_notifier(request), settings.public_url, background.add_task
    )


SettingsDep = Annotated[Settings, Depends(get_settings)]
NotifierDep = Annotated[Notifier, Depends(get_notifier)]
Conn = Annotated[sqlite3.Connection, Depends(get_conn)]
DispatcherDep = Annotated[Dispatcher, Depends(get_dispatcher)]
