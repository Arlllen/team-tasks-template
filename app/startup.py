"""Startup hardening: the data folders exist, and one log line says what is running.

Called once from the app lifespan, before the database is opened. On Railway the
volume mounts at `/data` and is empty on first boot, so `DATA_DIR`,
`DATA_DIR/backups` and the attachments' `DATA_DIR/files` with its `.incoming`
(TT-20a) are created here, and a folder the process cannot write stops the start
with a message that names the fix instead of a bare "unable to open database
file" from SQLite (or a failed first upload).
"""

from __future__ import annotations

import logging
import os
import tempfile
from collections.abc import Mapping

from app.config import DEFAULT_PUBLIC_URL, DEFAULT_SECRET_KEY, Settings

log = logging.getLogger(__name__)

# Railway sets this to the commit it deployed; everywhere else there is no sha.
VERSION_ENV = "RAILWAY_GIT_COMMIT_SHA"
DEV_VERSION = "dev"
# Set by Railway on every deploy: the warnings below are for a server, not a laptop.
RAILWAY_ENV = "RAILWAY_ENVIRONMENT"


def build_version(env: Mapping[str, str] | None = None) -> str:
    """The deployed git sha (`RAILWAY_GIT_COMMIT_SHA`), else "dev"."""
    source = os.environ if env is None else env
    return source.get(VERSION_ENV, "").strip() or DEV_VERSION


def _uid() -> str:
    getuid = getattr(os, "getuid", None)  # absent on Windows
    return str(getuid()) if callable(getuid) else "n/a"


def prepare_data_dir(settings: Settings) -> None:
    """Create `DATA_DIR`, `DATA_DIR/backups`, `DATA_DIR/files` and
    `DATA_DIR/files/.incoming` if missing and prove each is writable.

    Raises RuntimeError naming the folder and the likely fix when that fails.
    """
    folders = (settings.data_dir, settings.backups_dir, settings.files_dir, settings.incoming_dir)
    for folder in folders:
        try:
            folder.mkdir(parents=True, exist_ok=True)
            # A real write rather than os.access, which can disagree with the
            # filesystem on mounts; the anonymous probe file vanishes on close.
            with tempfile.TemporaryFile(dir=folder):
                pass
        except OSError as exc:
            raise RuntimeError(
                f"DATA_DIR folder {folder} cannot be created or written by this process "
                f"(uid {_uid()}): {exc}. On Railway the volume mounts as root; an image "
                "that runs as a non-root user needs the service variable RAILWAY_RUN_UID=0."
            ) from exc


def startup_line(settings: Settings, version: str) -> str:
    """The one line that says what started. Never carries the bot token value, nor a
    Teams one (TT-67: `teams=present` when the three TEAMS_* variables are set), nor a
    Microsoft one (TT-102: `microsoft=present` when the four MS_* are, else `off`)."""
    bot = "present" if settings.bot_token else "absent"
    teams = "present" if settings.teams_configured else "absent"
    microsoft = "present" if settings.microsoft_on else "off"
    return (
        f"team-tasks starting: version={version} port={settings.port} "
        f"data_dir={settings.data_dir.resolve()} bot_token={bot} teams={teams} "
        f"microsoft={microsoft}"
    )


def railway_warnings(settings: Settings, env: Mapping[str, str]) -> list[str]:
    """TT-103: on Railway (`RAILWAY_ENVIRONMENT` set), one plain line per setting that is
    missing or still its local default; nothing stops the start."""
    if not env.get(RAILWAY_ENV, "").strip():
        return []
    lines: list[str] = []
    if settings.secret_key == DEFAULT_SECRET_KEY:
        lines.append(
            f"SECRET_KEY is not set: the app uses the placeholder {DEFAULT_SECRET_KEY!r}; "
            "set a long random value."
        )
    if settings.public_url == DEFAULT_PUBLIC_URL:
        lines.append(
            f"PUBLIC_URL is not set: links and the bot's webhook point at {DEFAULT_PUBLIC_URL}; "
            "set the service's https address."
        )
    return lines


def prepare_startup(settings: Settings, env: Mapping[str, str] | None = None) -> str:
    """Log the startup line, then make sure the data folders exist. Returns the version.

    The line goes first so that a failed start still shows version, port and
    DATA_DIR in the deploy log right above the error.
    """
    version = build_version(env)
    log.info("%s", startup_line(settings, version))
    for line in railway_warnings(settings, os.environ if env is None else env):
        log.warning("%s", line)
    prepare_data_dir(settings)
    return version
