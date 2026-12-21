"""`install_teams(app, settings, transport)`: the one call app/main.py makes for Teams.

Teams is on in this process when the three variables are set (`TEAMS_APP_ID`,
`TEAMS_APP_PASSWORD`, `TEAMS_TENANT_ID`: `Settings.teams_configured`) AND there is a
transport to send through:

- the one `create_app` was given (the tests' recording fake, tests/teams_fakes.py);
- else `TEAMS_TRANSPORT=log` on a local run (an http PUBLIC_URL): `LogTeamsTransport`,
  each card's line in the log; refused on https (Teams stays off);
- else none: part 1 has no client to Microsoft (part 2 adds it), so Teams stays off
  even with the variables set, and one line says so.

On: the process-wide switch (`app.teams.use_transport`) and `app.state.notifier`
becomes an `OutletRouter` over the notifier that was there (Telegram, or the log) and a
`TeamsNotifier`. Off: the switch is cleared and the notifier is left exactly as it was.
The startup line says `teams=present|absent` (the variables, never a value).
"""

from __future__ import annotations

import logging

from fastapi import FastAPI

from app.config import Settings
from app.events import OutletRouter
from app.teams import use_transport
from app.teams.notifier import TeamsNotifier
from app.teams.transport import LogTeamsTransport, TeamsTransport

log = logging.getLogger(__name__)


def transport_from_settings(settings: Settings) -> TeamsTransport | None:
    """The transport the settings ask for, if any (part 1: the log one, local only)."""
    if settings.teams_transport != "log":
        return None
    if settings.public_url.lower().startswith("https://"):
        log.error("TEAMS_TRANSPORT=log is for local runs only (PUBLIC_URL is https): Teams is off")
        return None
    return LogTeamsTransport()


def install_teams(app: FastAPI, settings: Settings, transport: TeamsTransport | None) -> None:
    """Call after `install_bot` (the router wraps the notifier the bot put in place)."""
    if not settings.teams_configured:
        use_transport(None)
        return
    chosen = transport if transport is not None else transport_from_settings(settings)
    use_transport(chosen)
    if chosen is None:
        log.info("TEAMS_* are set, but this build has no Teams client yet: Teams is off")
        return
    app.state.notifier = OutletRouter(app.state.notifier, TeamsNotifier(chosen, settings.db_path))
    log.info("Teams is on (%s): notifications can go to Teams", type(chosen).__name__)
