"""The agent kit `/agents` (old name `/tools`) and the website's gear send: a zip built
in memory at request time, for one person.

    CLAUDE.md          agent-kit/CLAUDE.md.tmpl, rendered (below)
    tasks.mjs          the CLI (cli/tasks.mjs)
    tasks.config.json  written for the person (TT-41): {"url", "token", "person",
                       "username", "kit"}; the CLI reads it from its own folder, so
                       nothing has to be configured
    .mcp.json          written for the person (TT-45): the `team-tasks` MCP server,
                       `{PUBLIC_URL}/mcp?kit=N` with the same token as a bearer header
                       (no headers in a kit without a token); Claude Code picks
                       it up when the folder is opened, after one approval
    lib/*.mjs          the CLI's modules (cli/lib/, TT-49), next to it: tasks.mjs
                       imports them, so the folder travels whole
    README.md          agent-kit/README.md.tmpl, rendered: the kit's README, the
                       person's words first, then the CLI manual written for the
                       kit (cli/README.md is the repo's; the kit's file was
                       CLI-README.md until TT-41: the usual name is the one a
                       person opens)

The kit's version (TT-58): `KIT_VERSION`, one integer for the whole kit, rides in
`tasks.config.json` ("kit") and in the MCP url (`?kit=N`), so the server can tell
a kit that outlived it (app/mcp/server.py, the CLI's `X-Team-Tasks-Kit`). Bump it
by hand in every story that changes a kit source (`KIT_FILES`, the two templates
among them, and the rules `{RULES}` renders; not docs/TEAM.md: a team change does not
stale a kit); tests/test_kit_version.py pins the sources' hash and fails until the bump.

A template's marks: {PUBLIC_URL}; {KIT} (the kit's version, TT-58); {TEAM}
(the team page, app/team.py: the stored text, else the file TEAM_FILE, from its first
`## ` section on: the people, the boards, the rules, so the kit never goes stale when the
team changes; `NO_TEAM` without one);
{BOT} (the bot's @username, TT-103, or "the team's Telegram bot"); {TEAM_TITLE} ("the
<TEAM_NAME>" or "the team's", app/instance.py); {RULES} (get_contract's
rules and data traps, `render_rules`: one text for the kit and the contract, TT-78);
{PERSON} (the name with the @username) and {NAME} (the name alone) of the person the
kit is for.
A block between a line `{WITH_KEY}` and a
line `{END}` stays only when the kit carries a token; one between `{WITHOUT_KEY}`
and `{END}` only when it does not (a kit fetched with a bearer: a bearer never
mints another, TT-32); one between `{ADMIN}` and `{END}` only when the person is
an admin (TT-68: the admin commands, told to an admin's agent only; blocks do not
nest). Every source ships in the image: the Dockerfile copies `cli/`, `agent-kit/`
and `docs/TEAM.md` (the team file production names).
"""

from __future__ import annotations

import io
import json
import logging
import re
import sqlite3
import zipfile
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from app import clock, instance
from app.config import PROJECT_ROOT
from app.users import User

log = logging.getLogger(__name__)

KIT_FILENAME = "team-tasks-agent-kit.zip"
# The caption under the zip is in the person's language: `agents.caption` in
# app/bot/i18n/ (the dashboard's gear: `gear.kitHint`). The kit's own files
# stay English by design.
TEMPLATE_SUFFIX = ".tmpl"
# The label of the token a kit carries, from either door (the bot's `/agents`,
# the website's `GET /api/agent-kit`); the website counts it in its hourly five.
KIT_TOKEN_LABEL = "kit"
# TT-58: the kit's version (see the module doc). Every response of the app says the
# current one in the header (app/main.py); a kit sends its own in the same header
# (the CLI) or in the MCP url's query (`/mcp?kit=N`, the query wins). 2: TT-53 (step 1
# through the running Claude Code, the rules shared with get_contract, the CLI polish).
# 3: TT-60 (a teammate who has not opened the bot can be assigned; the CLI's `@Name`,
# the STATE column of `users`, the reasons of `unknown_assignee`). 4: TT-35 (mention a
# teammate with @username in a description or a comment; the CLI prints `mentions`).
# 5: TT-57 (the team's load: `tasks load`, the MCP's get_load, ten tools in step 1).
# 6: TT-62 (the kit manages no agent: the rules state facts, no mandated question or
# go-ahead; the kit updates itself: `upgrade` with the key the CLI finds, the bootstrap).
# 7: TT-64 (the load by week: `tasks load` is this week, --week / --from / --to / --all,
# the three groups of --user; the kit's tables say the week rule).
# 8: TT-21 (find: `tasks find` / `tasks links`, the MCP's search_tasks / get_task_links,
# twelve tools in step 1, the section "Finding things from the past").
# 9: TT-68 (an admin's kit has the section "Admin": `tasks people / allow / approve / role
# / remove`; a pasted task link is a task reference in the CLI and the tools).
# 10: TT-20a (files: `tasks attach`, `tasks download`, `comment --file`, `show` lists the
# files, the section "Files", get_task's `files`).
# 11: TT-38a (statuses: `tasks statuses` and `--add`, an admin's `tasks status`, `list
# --sort status` by the list's order, the paragraph under Statuses, the four built-ins
# English and a team's status by its one name).
# 12: TT-73 (the bot's `/attach` in "## The bot", and under Files the rule of TT-20c: a
# photo or a document sent to the bot as a reply to a task's message lands on that task).
# 13: TT-75 (the fifth built-in status Repeating: its row under Statuses, "the five
# built-in statuses"; `show` prints "repeat of" / "next repeat") and TT-76's kit side
# (the stale line and "## Versions" ask the person's permission; no "tell your person").
# 14: TT-78a (CLAUDE.md how to start on one screen, get_contract's rules rendered by
# {RULES}, the CLI's manual in README.md) with TT-77b.
# 15: TT-79b (update_tasks, thirteen tools in step 1; the CLI's `update` of several ids and
# `--batch`) with TT-80b (the reorder rule and the subtasks trap; `tasks download` in Files).
# 16: TT-80c (`tasks update ID --revision N`: one ID takes a revision).
# 17: TT-86b (`tasks delete` sends the numbers it saw, `--shown S,C,F`; Repeating is a
# top-level task's: the Statuses row and the contract's meaning).
# 18: TT-84b (`tasks find` prints each hit's task link and a title hit as "task text";
# `--title-file` / `--q-file`; the texts say a person filter is their own part).
# 21: TT-91 (the Files paragraph: HTML opens in a browser; `tasks download` asks for
# `download=1`), over TT-88's 20 (the rules: assignees and the deadline in the create
# itself, a task's texts are the person's; `tasks add` help and the README's wire).
# 22: TT-92 (`tasks comment ID --text-file PATH`: a comment's text from a UTF-8 file).
# 23: TT-93 (the contract's first rule: no private board reaches a token).
# 24: TT-94 (`attach_file`: fourteen tools in step 1, the Files paragraph).
# 25: TT-95 (`tasks delete`'s dry run and the MCP's confirm name the open tasks waiting for it).
# 26: TT-102 (`tasks people` shows a Microsoft email, `tasks approve ID --as @name`).
# 27: TT-103 (no team in the code: the bot's name, the team's title and admin are the
# instance's; board rules live in the team file).
# 28: TT-105 (the CLI's help and comments name no teammate and no board of theirs).
# 29: TT-105 (the examples' boards and people are the template's: `general`, @ann_example).
# 30: TT-106 / TT-107 (`create_board`, fifteen tools; `tasks board add`, `tasks team`).
# 31: the team's own (2026-12-22): a deadline always carries its year (`--deadline DD.MM`
# is refused); `tasks update ID --parent ID|none` and update_task's `parent_id` move a
# task between the levels of its board.
# 32: the team's own (2026-12-23): the team page's agent rules say which status a finished
# task takes (the team's "Готово"; Done is the asker's to set); the built-in Done is blue.
KIT_VERSION = 32
KIT_HEADER = "X-Team-Tasks-Kit"
KIT_QUERY = "kit"

# (name inside the zip, path relative to the repo root); a `.tmpl` source is rendered.
KIT_FILES: tuple[tuple[str, str], ...] = (
    ("CLAUDE.md", "agent-kit/CLAUDE.md.tmpl"),
    ("tasks.mjs", "cli/tasks.mjs"),
    # TT-49: the CLI's modules, in lib/ next to it as in the repo
    ("lib/api.mjs", "cli/lib/api.mjs"),
    ("lib/args.mjs", "cli/lib/args.mjs"),
    ("lib/commands.mjs", "cli/lib/commands.mjs"),
    ("lib/commands_admin.mjs", "cli/lib/commands_admin.mjs"),  # TT-68
    ("lib/commands_files.mjs", "cli/lib/commands_files.mjs"),  # TT-20a
    ("lib/commands_find.mjs", "cli/lib/commands_find.mjs"),  # TT-21
    ("lib/commands_kit.mjs", "cli/lib/commands_kit.mjs"),
    ("lib/commands_order.mjs", "cli/lib/commands_order.mjs"),
    ("lib/commands_read.mjs", "cli/lib/commands_read.mjs"),
    ("lib/commands_status.mjs", "cli/lib/commands_status.mjs"),  # TT-38a
    ("lib/commands_write.mjs", "cli/lib/commands_write.mjs"),
    ("lib/config.mjs", "cli/lib/config.mjs"),
    ("lib/dates.mjs", "cli/lib/dates.mjs"),
    ("lib/errors.mjs", "cli/lib/errors.mjs"),
    ("lib/format.mjs", "cli/lib/format.mjs"),
    ("README.md", "agent-kit/README.md.tmpl"),
)
# The file production's TEAM_FILE names (the image ships it); an instance names its own.
TEAM_SOURCE = "docs/TEAM.md"
# {TEAM} without a team file (TT-103).
NO_TEAM = "This tracker has no team file: `get_contract` lists the people and the boards."
# TT-62: the bootstrap the server hands out at GET /agent-kit/bootstrap.mjs (public: it
# holds no secret), not in the zip: an agent fetches it into a kit whose own CLI cannot
# refresh it (a kit from before versions, or a broken one), and it does `tasks
# upgrade`'s work. Its text is a kit source all the same: KIT_SOURCES, the version pin.
BOOTSTRAP_NAME = "bootstrap.mjs"
BOOTSTRAP_SOURCE = "agent-kit/bootstrap.mjs"
BOOTSTRAP_PATH = "/agent-kit/bootstrap.mjs"
# Every source a kit version covers (tests/test_kit_version.py hashes these).
KIT_SOURCES: tuple[tuple[str, str], ...] = (*KIT_FILES, (BOOTSTRAP_NAME, BOOTSTRAP_SOURCE))
# Not a source: written for the person, right after the CLI it sits next to.
CONFIG_NAME = "tasks.config.json"
CONFIG_AFTER = "tasks.mjs"
# TT-45: Claude Code's project MCP config, right after the CLI's; the server's name
# is what the tools are called by (`mcp__team-tasks__get_contract`).
MCP_CONFIG_NAME = ".mcp.json"
MCP_SERVER_NAME = "team-tasks"
MCP_PATH = "/mcp"

_MARKS = re.compile(r"\{(PUBLIC_URL|KIT|TEAM|TEAM_TITLE|BOT|RULES|PERSON|NAME)\}")
# The line between the rendered rules and the data traps (`render_rules`).
TRAPS_HEADING = "The data traps:"
_BLOCK = re.compile(r"^\{(WITH_KEY|WITHOUT_KEY|ADMIN)\}\n(.*?)^\{END\}\n", re.MULTILINE | re.DOTALL)


@dataclass(frozen=True)
class KitOwner:
    """The person a kit is for: their name and @username go into the kit; `admin` keeps
    the `{ADMIN}` blocks (TT-68)."""

    name: str
    username: str | None = None  # without the @
    admin: bool = False

    @classmethod
    def of(cls, user: User) -> KitOwner:
        return cls(user.name, user.username or None, user.is_admin)

    @property
    def handle(self) -> str | None:
        return f"@{self.username}" if self.username else None

    @property
    def person(self) -> str:
        """The name with the @username, like "Ann (@ann)", or the name alone."""
        return f"{self.name} ({self.handle})" if self.handle else self.name


@dataclass(frozen=True)
class KitSources:
    """The kit's source texts, read before any token is minted (a missing file mints nothing)."""

    files: tuple[tuple[str, str, str], ...]  # (name inside the zip, source path, text)
    team_md: str


def split_team(team_md: str) -> tuple[str, str]:
    """The team text cut where the kit starts it: (the title and intro before the first
    `## ` line, which no kit and no api token carries; the rest). Without a `## ` line the
    head is empty and the rest is the whole text. Line ends LF."""
    lines = team_md.replace("\r\n", "\n").split("\n")
    start = next((i for i, line in enumerate(lines) if line.startswith("## ")), 0)
    return "\n".join(lines[:start]), "\n".join(lines[start:])


def render_team(team_md: str) -> str:
    """The team file as the body of the kit's "Team and boards" section.

    Its title and intro (they speak about the repo) stay out: the text starts at
    the first `## ` heading, and every heading goes one level down (`## People`
    becomes `### People`) to sit under the template's own `##` heading. An empty
    text (no team file) is `NO_TEAM`.
    """
    if not team_md.strip():
        return NO_TEAM
    body: list[str] = []
    fenced = False
    for line in split_team(team_md)[1].split("\n"):
        if line.startswith("```"):
            fenced = not fenced
        body.append(f"#{line}" if not fenced and line.startswith("#") else line)
    return "\n".join(body).strip("\n")


def render_rules() -> str:
    """The `{RULES}` mark: get_contract's rules, then its data traps, one bullet each, in the
    contract's words (app/mcp/contract.py RULES, TRAPS), so the kit and the contract never
    drift; the zone's word is the team's, `clock.zoned`)."""
    from app.mcp.contract import RULES, TRAPS  # late: app.mcp.contract imports this module

    rules = "\n".join(f"- {clock.zoned(rule)}" for rule in RULES)
    traps = "\n".join(f"- {clock.zoned(trap)}" for trap in TRAPS)
    return f"{rules}\n\n{TRAPS_HEADING}\n\n{traps}"


def render_template(
    template: str,
    public_url: str,
    team_md: str | None = None,
    owner: KitOwner | None = None,
    *,
    with_key: bool = True,
) -> str:
    """Plain replacement in one pass, not str.format: the templates contain other braces,
    and a value put in (a person's name, the team text) is never read for marks again.

    {KIT}, {RULES}, {BOT} and {TEAM_TITLE} are always filled; {TEAM} only when `team_md`
    (the team file's text, empty for none) is given, and {PERSON} / {NAME} only when
    `owner` is; the other marks are left alone. The blocks are always resolved:
    `with_key` keeps the `{WITH_KEY}` ones, an admin `owner` the `{ADMIN}` ones (no owner: none).
    """
    keep = {"WITH_KEY" if with_key else "WITHOUT_KEY"}
    if owner is not None and owner.admin:
        keep.add("ADMIN")
    text = _BLOCK.sub(lambda m: m.group(2) if m.group(1) in keep else "", template)
    values = {
        "PUBLIC_URL": public_url.rstrip("/"),
        "KIT": str(KIT_VERSION),
        "RULES": render_rules(),
        "BOT": instance.bot_handle(),
        "TEAM_TITLE": instance.team_title(),
    }
    if team_md is not None:
        values["TEAM"] = render_team(team_md)
    if owner is not None:
        values["PERSON"] = owner.person
        values["NAME"] = owner.name
    return _MARKS.sub(lambda m: values.get(m.group(1), m.group(0)), text)


def kit_config(public_url: str, owner: KitOwner, token: str | None) -> str:
    """`tasks.config.json`: the address, the person's token (null without one), who it
    is, and the kit's version (TT-58)."""
    config = {
        "url": public_url.rstrip("/"),
        "token": token,
        "person": owner.name,
        "username": owner.handle,
        "kit": KIT_VERSION,
    }
    return json.dumps(config, ensure_ascii=False, indent=2) + "\n"


def mcp_url(public_url: str) -> str:
    """The kit's MCP address: `{PUBLIC_URL}/mcp?kit=N` (TT-58: the version rides in the
    url, so `claude mcp add` keeps its single `--header`)."""
    return f"{public_url.rstrip('/')}{MCP_PATH}?{KIT_QUERY}={KIT_VERSION}"


def mcp_config(public_url: str, token: str | None) -> str:
    """`.mcp.json`: the tracker's MCP endpoint for Claude Code, with the person's token
    as a bearer header (the same one as `tasks.config.json`); no headers without one."""
    server: dict[str, object] = {"type": "http", "url": mcp_url(public_url)}
    if token is not None:
        server["headers"] = {"Authorization": f"Bearer {token}"}
    config = {"mcpServers": {MCP_SERVER_NAME: server}}
    return json.dumps(config, ensure_ascii=False, indent=2) + "\n"


def read_kit_sources(
    root: Path = PROJECT_ROOT, conn: sqlite3.Connection | None = None
) -> KitSources:
    """Every source text of the kit. Raises OSError when one is missing. The team's text is
    not a source: app/team.py `team_text` (the stored page through `conn`, else the file)."""
    from app.team import team_text  # late: app.team imports app.errors, which imports this

    team_md = team_text(conn, root)
    files = tuple(
        (name, source, (root / source).read_text(encoding="utf-8")) for name, source in KIT_FILES
    )
    return KitSources(files, team_md)


def read_bootstrap(root: Path = PROJECT_ROOT) -> str:
    """The bootstrap's text as it is served. Raises OSError when it is missing."""
    return (root / BOOTSTRAP_SOURCE).read_text(encoding="utf-8")


def bootstrap_command(public_url: str) -> str:
    """The bash line that fetches and runs the bootstrap in the current folder."""
    url = public_url.rstrip("/")
    return f"curl -sSO {url}{BOOTSTRAP_PATH} && node {BOOTSTRAP_NAME}"


def bootstrap_command_ps(public_url: str) -> str:
    """The same in PowerShell (where Windows PowerShell's `curl` is Invoke-WebRequest)."""
    url = public_url.rstrip("/")
    return f"iwr {url}{BOOTSTRAP_PATH} -OutFile {BOOTSTRAP_NAME}; node {BOOTSTRAP_NAME}"


def _entry(name: str, stamp: tuple[int, int, int, int, int, int]) -> zipfile.ZipInfo:
    info = zipfile.ZipInfo(name, date_time=stamp)
    info.compress_type = zipfile.ZIP_DEFLATED
    # rwxr-xr-x for the CLI (it has a #!/usr/bin/env node line), rw------- for the
    # two configs (they hold the key), rw-r--r-- for the rest
    secret = name in (CONFIG_NAME, MCP_CONFIG_NAME)
    mode = 0o755 if name.endswith(".mjs") else 0o600 if secret else 0o644
    info.external_attr = (0o100000 | mode) << 16
    return info


def kit_texts(
    sources: KitSources,
    public_url: str,
    owner: KitOwner,
    token: str | None,
    *,
    with_key: bool | None = None,
) -> list[tuple[str, str]]:
    """Every file of the kit in the zip's order, as (name, text): the templates rendered,
    the two configs written for `owner` with `token` (None: no key in them). The key
    blocks follow the token unless `with_key` says otherwise (TT-58: the files endpoint
    renders the texts of a kit that keeps its own key, with configs that carry none)."""
    keyed = token is not None if with_key is None else with_key
    texts: list[tuple[str, str]] = []
    for name, source, text in sources.files:
        if source.endswith(TEMPLATE_SUFFIX):
            text = render_template(text, public_url, sources.team_md, owner, with_key=keyed)
        texts.append((name, text))
        if name == CONFIG_AFTER:
            texts.append((CONFIG_NAME, kit_config(public_url, owner, token)))
            texts.append((MCP_CONFIG_NAME, mcp_config(public_url, token)))
    return texts


def render_agent_kit(
    sources: KitSources, public_url: str, owner: KitOwner, token: str | None
) -> bytes:
    """The zip as bytes, for `owner`, carrying `token` (None: a kit without a key)."""
    stamp = datetime.now(UTC).timetuple()[:6]
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, text in kit_texts(sources, public_url, owner, token):
            archive.writestr(_entry(name, stamp), text.encode("utf-8"))
    return buffer.getvalue()
