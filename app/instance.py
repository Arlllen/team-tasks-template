"""The instance's own words (TT-103): what the tracker is called, whose team it is, the
bot's @username and the team file, for the texts that have no request at hand (the bot's
sentences, the sign-in pages, the kit, the MCP door's instructions).

`configure(settings)` sets them once per app (app/main.py `create_app`, before anything
is served); the bot's real @username comes later from getMe (`learn_bot_username`). Until
then the neutral defaults hold: "Team Tasks", no team name, no team file, no bot name.
"""

from __future__ import annotations

from pathlib import Path

from app import clock
from app.config import Settings

_settings = Settings(data_dir=Path("data"))
_learned_bot: str = ""


def configure(settings: Settings) -> None:
    """This app's settings become the instance's words (and its clock's zone)."""
    global _settings, _learned_bot
    _settings = settings
    _learned_bot = ""
    clock.set_team_timezone(settings.timezone)


def learn_bot_username(username: str) -> None:
    """getMe's answer (app/bot/setup.py): it wins over BOT_USERNAME."""
    global _learned_bot
    _learned_bot = username


def app_name() -> str:
    return _settings.app_name


def bot_username() -> str:
    """The bot's @username without "@": getMe's, else BOT_USERNAME, else empty."""
    return _learned_bot or _settings.bot_username


def bot_handle(fallback: str = "the team's Telegram bot") -> str:
    """`@name` for a text, or `fallback` while the bot's name is unknown."""
    name = bot_username()
    return f"@{name}" if name else fallback


def team_values(lang: str) -> dict[str, str]:
    """The bot's `{app}` and `{team}` in `lang`: English "the <TEAM_NAME> team's" /
    "the team's"; Ukrainian and Russian the words after "трекер задач" (TEAM_NAME_UK /
    TEAM_NAME_RU, else the team's name after "команди" / "команды", else that word alone)."""
    settings = _settings
    if lang == "uk":
        team = settings.team_name_uk or " ".join(filter(None, ("команди", settings.team_name)))
    elif lang == "ru":
        team = settings.team_name_ru or " ".join(filter(None, ("команды", settings.team_name)))
    else:
        team = f"the {settings.team_name} team's" if settings.team_name else "the team's"
    return {"app": settings.app_name, "team": team}


def team_title() -> str:
    """The kit's title words: "the <TEAM_NAME>" / "the team's" (before "task board")."""
    return f"the {_settings.team_name}" if _settings.team_name else "the team's"


def team_path() -> Path | None:
    """The team file (TEAM_FILE, relative ones from the repo root), None when unset."""
    return _settings.team_path


def team_file() -> str:
    """TEAM_FILE as set (a relative path is the repo's; empty: none)."""
    return _settings.team_file
