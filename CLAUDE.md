# Team Tasks: rules for the team's agent

The team's task tracker: a FastAPI server (Python 3.13) with a SQLite database, a
website (`app/static/`, Vue 3 vendored, no build step), a Telegram bot (`app/bot/`), an
MCP door (`app/mcp/`) and a Node CLI for agents (`cli/`, no dependencies). `README.md`
is how it is installed (POSIX and PowerShell), run, fixed, updated and what the admin
does first; read it before anything else.

## Run and deploy

- Local: `python -m app` serves `http://127.0.0.1:8101` with `.env` (copied from
  `.env.example`); `python scripts/admin.py --help` lists its commands (users, roles,
  the allowlist, restore) on the same `DATA_DIR`. Start it in the background (README,
  Install, step 2).
- Production: one Railway service built from the `Dockerfile`, a volume at `/data`,
  `RAILWAY_RUN_UID=0`; deploy with `railway up --ci` (or a push, when the service is
  connected to GitHub). `GET /health` answers `{"ok":true,"version":"dev","db":"ok"}`;
  `version` is the commit SHA when Railway sets one.
- Something fails: README, Troubleshooting (the log lines and their fixes).
- Updates come from upstream as plain commits (README, Update). Prefer taking them over
  editing the app's code: a local change to `app/` or `cli/` conflicts with the next one.

## Where things live

- Everything the tracker knows: `DATA_DIR` (`/data` on Railway): `tasks.db`,
  `backups/` (a full image at every start and nightly, `BACKUPS_KEEP` kept, default 30), `files/` (attachments),
  `avatars/`. Restoring an image: README, "Restore a backup".
- The instance's words and switches: environment variables. Server settings are in
  `.env.example`; on Railway they are the service's variables.
- The team: the team page (people, boards, rules for agents), stored in the database and
  edited by an admin (the gear, **Team page**, or `tasks team set`); `docs/TEAM.md`
  (`TEAM_FILE`) answers until one is saved. The kit and `get_contract` read it.

## Never

- Commit `.env`, a bot token, a secret or a teammate's API key: secrets live in `.env`
  (git-ignored) and in Railway variables only. A bot token pasted in a chat is burnt:
  the human revokes it in BotFather and pastes the new one in Railway.
- Test on the team's live boards: writes can notify real people. Use a local
  instance (README, Install, step 2).
- Delete `DATA_DIR` or the Railway volume: it is the only copy of the team's work
  besides its backups.
