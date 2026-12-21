"""The team's clock: its time zone and its day (a deadline button's "today", a late task,
the load's week, a search's day, an admin report's date). The zone is the `TIMEZONE`
setting (Europe/Kyiv by default), set at startup (`set_team_timezone`). Read it through
the module (`clock.team_today()`, `clock.team_zone()`), so a test that pins the day
(`monkeypatch.setattr(clock, "team_today", ...)`) pins it for every caller."""

from __future__ import annotations

import logging
from datetime import UTC, date, datetime, tzinfo
from functools import cache
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.config import DEFAULT_TIMEZONE

log = logging.getLogger(__name__)

TEAM_TIMEZONE = DEFAULT_TIMEZONE
# The zone's word the agents' texts are written with (contract rules, tool descriptions,
# errors): DEFAULT_TIMEZONE's city. `zoned` puts the team's own zone in its place.
TEXT_ZONE_WORD = "Kyiv"


def set_team_timezone(name: str) -> None:
    """The instance's zone (app/instance.py `configure`); the cached zone is dropped."""
    global TEAM_TIMEZONE
    if name != TEAM_TIMEZONE:
        TEAM_TIMEZONE = name
        team_zone.cache_clear()


@cache
def team_zone() -> tzinfo:
    """The team's zone; UTC, with one warning, on a system without the zone's data."""
    try:
        return ZoneInfo(TEAM_TIMEZONE)
    except ZoneInfoNotFoundError:
        log.warning("time zone %s is not available: the team's days count in UTC", TEAM_TIMEZONE)
        return UTC


def team_today() -> date:
    """The team's day, not the server's UTC day."""
    return datetime.now(team_zone()).date()


def zone_word() -> str:
    """The team's zone as a word in a sentence: the name's last part ("Kyiv" for
    Europe/Kyiv, "New York" for America/New_York, "UTC")."""
    return TEAM_TIMEZONE.rsplit("/", 1)[-1].replace("_", " ")


def zoned(text: str) -> str:
    """A text written with TEXT_ZONE_WORD ("(Kyiv)", "a Kyiv day") in the team's zone's
    word; the same text when the zone is Europe/Kyiv."""
    word = zone_word()
    return text if word == TEXT_ZONE_WORD else text.replace(TEXT_ZONE_WORD, word)
