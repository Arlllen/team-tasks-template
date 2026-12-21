"""Settings from the environment (a `.env` in the repo root is loaded when present).

Everything configurable lives here: env-driven `Settings` plus the fixed lists
(statuses, TTLs) the rest of the app imports as constants.
"""

from __future__ import annotations

import logging
import os
import re
import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass, fields
from datetime import timedelta
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from dotenv import load_dotenv

log = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parents[1]

# The four built-in statuses, from Monday, in their order (TT-38a: the tracker's list is
# the `statuses` table, app/statuses.py; migration 20 seeds these four, the Monday import
# maps to them). A status is stored by its name. TT-75: this stays the Monday four (the
# frozen image upgrade of migration 20, the Monday planner); the built-ins are five.
STATUSES: tuple[str, ...] = ("Not Started", "Working on it", "Stuck", "Done")
# The one that celebrates, answers the CLI's `done` and gets "done N days late"; every
# other "is it finished" question asks whether the status closes (app/statuses.py).
DONE_STATUS = "Done"
# The status of every new task, fixed (never "the first of the list": an admin reorders it).
DEFAULT_STATUS = "Not Started"
# TT-75: the fifth built-in, open: a task in it set Done comes back as next week's copy
# (app/repeats.py). Migration 22 adds it right after Not Started.
REPEATING_STATUS = "Repeating"
# The built-in statuses, in the seed's order (migration 20's four, then migration 22's):
# every "is it a built-in" reader asks this, never STATUSES.
BUILTIN_STATUSES: tuple[str, ...] = (*STATUSES, REPEATING_STATUS)

SESSION_TTL_DAYS = 30
# One hour: the bot's "Open tasks in browser" button may be pressed a while after
# the message arrived. A link signs in any number of devices within it (2026-12-17).
LOGIN_LINK_TTL_MIN = 60
# The nightly images kept (`BACKUPS_KEEP`, 1..BACKUP_KEEP_MAX); `manual-*` ones are never
# rotated. An image is the database as text, no attachment bytes: megabytes.
BACKUP_KEEP = 30
BACKUP_KEEP_MAX = 3650

DEFAULT_PORT = 8101
DEFAULT_PUBLIC_URL = "http://127.0.0.1:8101"
DEFAULT_SECRET_KEY = "change-me"
# The instance's names (TT-103): what the bar, the bot and the kit call the tracker, and
# its time zone. The team's own words come from the environment, never from the code.
DEFAULT_APP_NAME = "Team Tasks"
DEFAULT_TIMEZONE = "Europe/Kyiv"
# ADMIN_API_TOKEN (TT-06) counts only from this length on; shorter is ignored.
ADMIN_API_TOKEN_MIN = 32

# Attachments (TT-20a; the owner's rulings 2026-09-25 ~17:30, docs/DECISIONS.md).
MIB = 1024 * 1024
# A file over 15 MiB is refused (413 `file_too_large`); over 5 MiB the clients ask
# first ("our server is weak"): a speed bump of the CLI, the dashboard and the bot,
# not a rule of the server.
FILE_MAX_BYTES = 15 * MIB
FILE_BUMP_BYTES = 5 * MIB
# One request: at most 10 files and 32 MiB of body, counted while it streams.
REQUEST_MAX_FILES = 10
REQUEST_MAX_BYTES = 32 * MIB
# The team's file space (`FILES_QUOTA_MB`): the bytes of every attachment row, live and
# in the trash; an upload that does not fit evicts the oldest bytes first.
FILES_QUOTA_MB_DEFAULT = 200
# The second guard: an upload never leaves the volume with less free than this.
FREE_SPACE_FLOOR_BYTES = 64 * MIB
# A deleted file's bytes stay this long (a restore on the same volume brings it back).
TRASH_KEEP = timedelta(days=30)
# Bytes without a row and unfinished uploads are swept once this old.
INCOMING_MAX_AGE = timedelta(hours=1)

# Microsoft Teams, the second notification outlet (TT-67). The transports a build knows by
# name (`TEAMS_TRANSPORT`): part 1 has only `log`, for local runs (app/teams/setup.py).
TEAMS_TRANSPORTS: tuple[str, ...] = ("log",)

# TT-102: sign in with Microsoft (one Entra tenant). MS_TENANT_ID is the Directory (tenant)
# ID GUID: the callback checks `tid` and `iss` against it, so a domain name or `common`
# would let every sign-in fail; anything but a GUID switches the sign-in off.
_GUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
_DOMAIN_RE = re.compile(
    r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+$"
)

# A `Settings` field whose name ends so is a secret: its value never shows in the repr.
SECRET_FIELD_SUFFIXES: tuple[str, ...] = ("token", "secret", "password", "key")

_PHONE_RE = re.compile(r"^\+\d{7,15}$")
# Telegram usernames: 5-32 of a-z, 0-9, _ (case-insensitive). 3 is accepted too,
# for old/short and collectible names; anything else is certainly not one.
_USERNAME_RE = re.compile(r"^[a-z0-9_]{3,32}$")


def normalize_phone(raw: str) -> str | None:
    """Return an E.164 phone (`+380501234567`) or None when it cannot be one.

    Accepts the shapes people and Telegram actually produce: spaces, dashes,
    dots and brackets are dropped, a `00` prefix becomes `+`, and a bare digit
    string (Telegram contacts often come without the plus) gets a `+`.
    """
    cleaned = re.sub(r"[\s\-().]", "", raw.strip())
    if cleaned.startswith("00"):
        cleaned = "+" + cleaned[2:]
    if cleaned and not cleaned.startswith("+"):
        cleaned = "+" + cleaned
    return cleaned if _PHONE_RE.match(cleaned) else None


def normalize_username(raw: str) -> str | None:
    """A Telegram username as the allowlist stores it: lower-case, without `@`.

    `@Ann_K`, `ann_k` and ` ANN_K ` all become `ann_k`; None when the
    text cannot be a username.
    """
    cleaned = raw.strip().removeprefix("@").lower()
    return cleaned if _USERNAME_RE.match(cleaned) else None


_NOT_SLUG_RE = re.compile(r"[^a-z0-9]+")


def slugify(name: str) -> str:
    """`Sales Board` -> `sales-board`; accents are dropped (`Cafe`), other scripts vanish."""
    ascii_text = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode("ascii")
    return _NOT_SLUG_RE.sub("-", ascii_text.lower()).strip("-")


@dataclass(frozen=True)
class PrivateBoardSeed:
    """TT-93's first private board, created once at startup when its owner exists
    (app/boards.py `seed_private_board`): the owner's username, the board's name (the slug
    is derived), and the spellings of a second viewer's first name, lower-case (one person
    of that name views it from the start; two are never guessed between)."""

    owner: str
    name: str
    viewer_first_names: tuple[str, ...] = ()

    @property
    def slug(self) -> str:
        return slugify(self.name)


def _split_csv(value: str) -> list[str]:
    return [part.strip() for part in value.split(",") if part.strip()]


def _value(env: Mapping[str, str], key: str) -> str:
    """Stripped env value; a value that is only a `# comment` counts as empty.

    python-dotenv reads `KEY=   # note` as the value `# note`, so an old-style
    .env copied from the example would otherwise enable a bogus bot token.
    """
    value = env.get(key, "").strip()
    return "" if value.startswith("#") else value


def _usernames(env: Mapping[str, str], key: str) -> tuple[str, ...]:
    names: list[str] = []
    for raw in _split_csv(_value(env, key)):
        name = normalize_username(raw)
        if name is None:
            log.warning("%s: skipping %r, not a Telegram username", key, raw)
        elif name not in names:
            names.append(name)
    return tuple(names)


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    public_url: str = DEFAULT_PUBLIC_URL
    secret_key: str = DEFAULT_SECRET_KEY
    bot_token: str = ""
    bot_webhook_secret: str = ""
    allowed_phones: tuple[str, ...] = ()
    allowed_usernames: tuple[str, ...] = ()
    admin_telegram_ids: tuple[int, ...] = ()
    admin_usernames: tuple[str, ...] = ()
    port: int = DEFAULT_PORT
    # The bot's @username without "@": the fallback when getMe has not answered (TT-103:
    # no default; app/instance.py `bot_username`).
    bot_username: str = ""
    # TT-103, the instance's names: the app's (the bar, the tab, the bot), the team's in
    # English ("the {team_name} team's task tracker") and, for the bot's Ukrainian and
    # Russian greeting, the words after "трекер задач" (empty: "the team's", "команди").
    app_name: str = DEFAULT_APP_NAME
    team_name: str = ""
    team_name_uk: str = ""
    team_name_ru: str = ""
    # The instance's team file (people, boards, the team's own rules: the kit's "Team and
    # boards" and get_contract), a path from the repo root; empty: none.
    team_file: str = ""
    # The boards a FRESH database starts with, as (slug, name) (SEED_BOARDS: names, slugs
    # derived); an existing database is never touched (app/db.py migration 5).
    seed_boards: tuple[tuple[str, str], ...] = ()
    private_board: PrivateBoardSeed | None = None
    timezone: str = DEFAULT_TIMEZONE
    # A bootstrap bearer for the Monday import night (TT-06): set on Railway right
    # before the import, unset right after. It authenticates as the first active
    # admin on the admin endpoints and the dry run's two reads only (app/auth.py).
    admin_api_token: str = ""
    # TT-20a: the team's file space in MB (`FILES_QUOTA_MB`), see FILES_QUOTA_MB_DEFAULT.
    files_quota_mb: int = FILES_QUOTA_MB_DEFAULT
    # TT-108: how many nightly images the rotation keeps (`BACKUPS_KEEP`).
    backups_keep: int = BACKUP_KEEP
    # TT-67: our Teams bot (the company tenant's Azure Bot: its app id, client secret and
    # tenant id; part 2's checklist hands them over). All three set = Teams configured;
    # any missing = off. `teams_transport` names a local stand-in (`log`), see
    # app/teams/setup.py; never a value in a log line.
    teams_app_id: str = ""
    teams_app_password: str = ""  # a secret: masked in the repr (`__repr__`)
    teams_tenant_id: str = ""
    teams_transport: str = ""
    # TT-102: sign in with Microsoft (app/microsoft.py): the Entra app's id, its client
    # secret (masked in the repr), the company tenant and the email domains let through
    # (lower-case). All four set = on; any missing = off (no button, the routes 404).
    ms_client_id: str = ""
    ms_client_secret: str = ""
    ms_tenant_id: str = ""
    ms_allowed_domains: tuple[str, ...] = ()

    def __repr__(self) -> str:
        """Every field, a secret's value as `***` (TT-73): a field whose name ends in
        `token`, `secret`, `password` or `key` (the bot token, the webhook secret, the
        session secret, ADMIN_API_TOKEN, the Teams password, and any one added later). An
        empty one still reads `''` (not set tells nothing). `str()` is this too."""
        shown = (
            f"{item.name}='***'"
            if item.name.endswith(SECRET_FIELD_SUFFIXES) and getattr(self, item.name)
            else f"{item.name}={getattr(self, item.name)!r}"
            for item in fields(self)
        )
        return f"{type(self).__name__}({', '.join(shown)})"

    @property
    def team_path(self) -> Path | None:
        """The team file as a path (relative ones from the repo root), None when unset."""
        if not self.team_file:
            return None
        path = Path(self.team_file)
        return path if path.is_absolute() else PROJECT_ROOT / path

    @property
    def db_path(self) -> Path:
        return self.data_dir / "tasks.db"

    @property
    def backups_dir(self) -> Path:
        return self.data_dir / "backups"

    @property
    def avatars_dir(self) -> Path:
        """Profile photos the bot fetched from Telegram (TT-14), `<user id>.jpg`."""
        return self.data_dir / "avatars"

    @property
    def files_dir(self) -> Path:
        """The attachments' bytes (TT-20a), one file per attachment named by its id."""
        return self.data_dir / "files"

    @property
    def incoming_dir(self) -> Path:
        """Uploads in progress: on the volume, so the last step is a rename, never a copy."""
        return self.files_dir / ".incoming"

    @property
    def files_quota_bytes(self) -> int:
        return self.files_quota_mb * MIB

    @property
    def secure_cookies(self) -> bool:
        return self.public_url.lower().startswith("https://")

    @property
    def teams_configured(self) -> bool:
        """TT-67: the three TEAMS_* variables are set (a transport is still needed)."""
        return bool(self.teams_app_id and self.teams_app_password and self.teams_tenant_id)

    @property
    def microsoft_on(self) -> bool:
        """TT-102: the four MS_* variables are set: the Microsoft sign-in is on."""
        return bool(
            self.ms_client_id
            and self.ms_client_secret
            and self.ms_tenant_id
            and self.ms_allowed_domains
        )

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> Settings:
        data_dir = Path(_value(env, "DATA_DIR") or "data")
        if not data_dir.is_absolute():
            # Relative paths are anchored at the repo root, not the cwd, so the
            # server, scripts/admin.py and start.ps1 always share one DB.
            data_dir = PROJECT_ROOT / data_dir

        phones: list[str] = []
        for raw in _split_csv(_value(env, "ALLOWED_PHONES")):
            phone = normalize_phone(raw)
            if phone is None:
                log.warning("ALLOWED_PHONES: skipping %r, not an E.164 phone", raw)
            elif phone not in phones:
                phones.append(phone)

        allowed_usernames = _usernames(env, "ALLOWED_USERNAMES")
        admin_usernames = _usernames(env, "ADMIN_USERNAMES")

        admin_ids: list[int] = []
        for raw in _split_csv(_value(env, "ADMIN_TELEGRAM_IDS")):
            try:
                admin_ids.append(int(raw))
            except ValueError:
                log.warning("ADMIN_TELEGRAM_IDS: skipping %r, not an integer", raw)

        bot_username = ""
        raw_bot = _value(env, "BOT_USERNAME")
        if raw_bot:
            parsed = normalize_username(raw_bot)
            if parsed is None:
                log.warning("BOT_USERNAME: %r is not a Telegram username, ignored", raw_bot)
            else:
                bot_username = parsed

        admin_api_token = _value(env, "ADMIN_API_TOKEN")
        if admin_api_token and len(admin_api_token) < ADMIN_API_TOKEN_MIN:
            log.warning("ADMIN_API_TOKEN ignored: shorter than %d characters", ADMIN_API_TOKEN_MIN)
            admin_api_token = ""

        quota_raw = _value(env, "FILES_QUOTA_MB")
        files_quota_mb = FILES_QUOTA_MB_DEFAULT
        if quota_raw:
            if quota_raw.isascii() and quota_raw.isdigit() and 0 < int(quota_raw) <= 1_000_000:
                files_quota_mb = int(quota_raw)
            else:
                log.warning(
                    "FILES_QUOTA_MB: %r is not a whole number of MB (1 or more), using %d",
                    quota_raw,
                    FILES_QUOTA_MB_DEFAULT,
                )

        keep_raw = _value(env, "BACKUPS_KEEP")
        backups_keep = BACKUP_KEEP
        if keep_raw:
            if keep_raw.isascii() and keep_raw.isdigit() and 0 < int(keep_raw) <= BACKUP_KEEP_MAX:
                backups_keep = int(keep_raw)
            else:
                log.warning(
                    "BACKUPS_KEEP: %r is not a whole number from 1 to %d, using %d",
                    keep_raw,
                    BACKUP_KEEP_MAX,
                    BACKUP_KEEP,
                )

        teams_transport = _value(env, "TEAMS_TRANSPORT").lower()
        if teams_transport and teams_transport not in TEAMS_TRANSPORTS:
            log.warning(
                "TEAMS_TRANSPORT: %r is not one this build knows (%s), ignored",
                teams_transport,
                ", ".join(TEAMS_TRANSPORTS),
            )
            teams_transport = ""

        ms_tenant_id = _value(env, "MS_TENANT_ID").lower()
        if ms_tenant_id and not _GUID_RE.match(ms_tenant_id):
            log.warning(
                "MS_TENANT_ID: %r is not the Directory (tenant) ID GUID, Microsoft sign-in off",
                ms_tenant_id,
            )
            ms_tenant_id = ""
        ms_domains: list[str] = []
        for raw in _split_csv(_value(env, "MS_ALLOWED_DOMAINS")):
            domain = raw.lower().removeprefix("@")
            if not _DOMAIN_RE.match(domain):
                log.warning("MS_ALLOWED_DOMAINS: skipping %r, not a domain", raw)
            elif domain not in ms_domains:
                ms_domains.append(domain)

        port_raw = _value(env, "PORT")
        try:
            port = int(port_raw) if port_raw else DEFAULT_PORT
        except ValueError:
            log.warning("PORT: %r is not an integer, using %d", port_raw, DEFAULT_PORT)
            port = DEFAULT_PORT

        return cls(
            data_dir=data_dir.resolve(),
            app_name=_value(env, "APP_NAME") or DEFAULT_APP_NAME,
            team_name=_value(env, "TEAM_NAME"),
            team_name_uk=_value(env, "TEAM_NAME_UK"),
            team_name_ru=_value(env, "TEAM_NAME_RU"),
            team_file=_value(env, "TEAM_FILE"),
            seed_boards=_seed_boards(_value(env, "SEED_BOARDS")),
            private_board=_private_board(env),
            timezone=_timezone(_value(env, "TIMEZONE")),
            public_url=(_value(env, "PUBLIC_URL") or DEFAULT_PUBLIC_URL).rstrip("/"),
            secret_key=_value(env, "SECRET_KEY") or DEFAULT_SECRET_KEY,
            bot_token=_value(env, "BOT_TOKEN"),
            bot_webhook_secret=_value(env, "BOT_WEBHOOK_SECRET"),
            allowed_phones=tuple(phones),
            allowed_usernames=allowed_usernames,
            admin_telegram_ids=tuple(admin_ids),
            admin_usernames=admin_usernames,
            port=port,
            bot_username=bot_username,
            admin_api_token=admin_api_token,
            files_quota_mb=files_quota_mb,
            backups_keep=backups_keep,
            teams_app_id=_value(env, "TEAMS_APP_ID"),
            teams_app_password=_value(env, "TEAMS_APP_PASSWORD"),
            teams_tenant_id=_value(env, "TEAMS_TENANT_ID"),
            teams_transport=teams_transport,
            ms_client_id=_value(env, "MS_CLIENT_ID"),
            ms_client_secret=_value(env, "MS_CLIENT_SECRET"),
            ms_tenant_id=ms_tenant_id,
            ms_allowed_domains=tuple(ms_domains),
        )


def _seed_boards(raw: str) -> tuple[tuple[str, str], ...]:
    """SEED_BOARDS: board names, comma-separated, each slug derived from its name, or given
    after `=` (`Field Sales=sales`, an old instance's hand-picked slug); a
    name without Latin letters or digits, or a second one of a slug, is skipped, logged."""
    boards: list[tuple[str, str]] = []
    for item in _split_csv(raw):
        raw_name, _, raw_slug = item.partition("=")
        name = " ".join(raw_name.split())
        slug = slugify(raw_slug or name)
        if not name or not slug:
            log.warning("SEED_BOARDS: skipping %r, no Latin letters or digits for a slug", item)
        elif any(slug == seen for seen, _ in boards):
            log.warning("SEED_BOARDS: skipping %r, its slug %s is taken", item, slug)
        else:
            boards.append((slug, name))
    return tuple(boards)


def _private_board(env: Mapping[str, str]) -> PrivateBoardSeed | None:
    """PRIVATE_BOARD_OWNER (a username) and PRIVATE_BOARD_NAME, both or nothing;
    PRIVATE_BOARD_VIEWER: the spellings of a second viewer's first name, comma-separated."""
    raw_owner = _value(env, "PRIVATE_BOARD_OWNER")
    name = " ".join(_value(env, "PRIVATE_BOARD_NAME").split())
    if not raw_owner and not name:
        return None
    owner = normalize_username(raw_owner) if raw_owner else None
    if owner is None or not slugify(name):
        log.warning(
            "PRIVATE_BOARD_OWNER / PRIVATE_BOARD_NAME: a username and a name with Latin "
            "letters are both needed; no private board is seeded"
        )
        return None
    viewers = tuple(part.casefold() for part in _split_csv(_value(env, "PRIVATE_BOARD_VIEWER")))
    return PrivateBoardSeed(owner, name, viewers)


def _timezone(raw: str) -> str:
    """TIMEZONE: an IANA zone name; unset or unknown is DEFAULT_TIMEZONE."""
    if not raw:
        return DEFAULT_TIMEZONE
    try:
        ZoneInfo(raw)
    except (ZoneInfoNotFoundError, ValueError):
        log.warning(
            "TIMEZONE: %r is not a time zone this host knows, using %s", raw, DEFAULT_TIMEZONE
        )
        return DEFAULT_TIMEZONE
    return raw


def load_settings() -> Settings:
    """Settings for a real run: `.env` from the repo root (if any), then os.environ.

    Variables already present in the process environment win over `.env`.
    """
    load_dotenv(PROJECT_ROOT / ".env", override=False)
    return Settings.from_env(os.environ)
