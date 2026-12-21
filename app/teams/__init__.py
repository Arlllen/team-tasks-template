"""Microsoft Teams, a second notification outlet next to the Telegram bot (TT-67).

Mechanism A (the owner, 2026-09-25): our own Teams bot, a personal chat with each
person who connects it; Teams only receives notifications, nothing is written from it.
Part 1 (this package) is the outlet without the tenant: the link table's rows
(`links.py`), the card (`card.py`), the transport seam (`transport.py`), the notifier
over it (`notifier.py`) and the wiring (`setup.py`). Part 2 adds the client to
Microsoft, the bot's endpoint and the Connect flow.

Whether Teams is on is a fact of the running process, kept here: `create_app` sets it
once (`setup.install_teams`: the three `TEAMS_*` variables AND a transport, else off),
and the outbox's rule of rows (app/events.py `delivery_outlets`), `GET /api/me` and the
bot's `/notify_settings` read it. Off by default: a process that never set it (a
script, a test that did not) has Teams absent, so nothing changes for Telegram.
"""

from __future__ import annotations

from app.teams.transport import TeamsTransport

_transport: TeamsTransport | None = None


def use_transport(transport: TeamsTransport | None) -> None:
    """Teams on through `transport` in this process, or off (None)."""
    global _transport
    _transport = transport


def current_transport() -> TeamsTransport | None:
    return _transport


def teams_available() -> bool:
    """Teams is configured on this server (the variables and a transport)."""
    return _transport is not None
