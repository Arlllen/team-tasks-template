# Team Tasks

A small task tracker for one team: boards of tasks, comments and files, a website (EN,
UK, RU), a Telegram bot that lets people in and notifies them, and a CLI and an MCP
server for each teammate's AI agent. One server, one SQLite file, on Railway.

It is handed to your team for its own internal use; there is no licence to pass it on.

Two readers: a person who is not a developer and the agent installing it for them.
**Agent: follow Install in order. Speak the human's language.**

> **When to ask a human, and whom.** The installing human decides every name and every
> person: the five answers below, who is an admin, who gets in. Only the human can pay,
> log in, create the bot and click in Railway's website. Nothing in this README needs
> the software's author. A step that fails is in Troubleshooting. If the code itself is
> broken (the same error after the fix the table names), open an issue in the upstream
> repository (Update) with the command, its exit code and the log lines; never paste a
> token or a secret into it.

## Ask the human first

Write the answers down; Install uses them as `<ANSWER-1>` to `<ANSWER-5>`.

1. **The tracker's name** on the site and in the bot (`APP_NAME`, e.g. `Product Tasks`).
2. **The team's name** (`TEAM_NAME`, e.g. `Product`: "the Product team's task tracker").
   Optional: the Ukrainian and Russian words after "трекер задач" (`TEAM_NAME_UK`,
   `TEAM_NAME_RU`); without them the bot says "команди Product" / "команды Product".
3. **The time zone** of the team's day (`TIMEZONE`, an IANA name like `Europe/Warsaw`).
   Server deadlines, "overdue" and the load's weeks count in it. Unknown names fall
   back to `Europe/Kyiv` (the log says so).
4. **The admin's Telegram @username** (`ADMIN_USERNAMES`, without `@`; several: a comma
   list). The human sees it in Telegram, Settings, under their name. No username at all:
   that is fine, step 5 says what to do.
5. **Starting boards** (`SEED_BOARDS`, optional, new DB only). Use unique Latin slugs,
   e.g. `Design=design,Other=other`.

## What only the human does

1. Creates a Railway account at railway.com and picks the **Hobby** plan (Costs). The
   trial credit is enough to try it, but the service stops when the credit ends.
2. Logs the Railway CLI in on this machine: `railway login` (a browser opens; without
   one, `railway login --browserless`). `railway whoami` then prints their account.
3. Creates the bot: in Telegram open `@BotFather`, send `/newbot`, give a name (the
   tracker's name) and a username ending in `bot`. BotFather answers with a **token**.
   The token goes only into Railway's website (Install, step 6): never into a file, a
   commit or the chat. If it was pasted in the chat anyway: send `/revoke` to BotFather,
   pick the bot, and use the new token it gives.
4. Clicks in Railway's website when the agent asks (steps 6, 8 (optional) and 9).
5. After the deploy: opens the bot in Telegram, presses **Start**, then the first hour.

## Install (the agent's steps)

Every block comes in two forms: **POSIX** (macOS, Linux) and **PowerShell**
(Windows PowerShell 5.1 and PowerShell 7). In PowerShell: one command per line (5.1 has
no `&&`), `curl.exe` (in 5.1 `curl` is a different command), `.venv\Scripts\` where POSIX
has `.venv/bin/`. A block marked "both" is the same in either shell. Run the commands from
this folder (the one holding this README). Railway CLI facts: docs.railway.com, CLI.

### 1. Tools

Python 3.13, git and the Railway CLI.

POSIX:
```
python3 --version
git --version
railway --version
```
PowerShell:
```
py -3.13 --version
git --version
railway --version
```

You should see `Python 3.13.x`, a git version and a railway version.
If not: Python missing or older: python.org, or `winget install Python.Python.3.13`
(Windows), `brew install python@3.13` (macOS). Railway CLI missing: `brew install
railway` (macOS), `scoop install railway` (Windows), `bash <(curl -fsSL
railway.com/install.sh)` (macOS, Linux). A new install needs a new terminal. When
`python3` stays older next to a new 3.13, write `python3.13` wherever POSIX says `python3`.

### 2. Try it locally (no Railway, no bot)

This proves the code runs on this machine. No bot locally: the printed link is the way
in (the sign-in page says the bot is not connected). Keep `PUBLIC_URL` at its default
in `.env`.

POSIX:
```
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
cp .env.example .env
.venv/bin/python scripts/admin.py create-user --name "Admin" --username admin --role admin
.venv/bin/python scripts/admin.py login-link --user 1
```
PowerShell:
```
py -3.13 -m venv .venv
.venv\Scripts\pip install -r requirements.txt
Copy-Item .env.example .env
.venv\Scripts\python scripts\admin.py create-user --name "Admin" --username admin --role admin
.venv\Scripts\python scripts\admin.py login-link --user 1
```

You should see pip end with `Successfully installed ...` (a `[notice]` about a newer pip
is harmless), then `created user 1`, then a link `http://127.0.0.1:8101/auth/login/...`
(valid for an hour).
If not: if pip fails, check Python 3.13 first (step 1). Run `create-user` once. A second
run adds a user. See `list-users` for IDs.

Start the server in the background, wait for it, check it, stop it. Its log goes to
`data/server.log` (`data/` is git-ignored).

POSIX:
```
nohup .venv/bin/python -m app > data/server.log 2>&1 &
echo $! > data/server.pid
sleep 5
curl -s http://127.0.0.1:8101/health
kill $(cat data/server.pid)
```
PowerShell:
```
Start-Process .venv\Scripts\python.exe -ArgumentList "-m","app" -WindowStyle Hidden -RedirectStandardError data\server.log -RedirectStandardOutput data\server.out.log
Start-Sleep -Seconds 5
curl.exe -s http://127.0.0.1:8101/health
Get-NetTCPConnection -LocalPort 8101 -State Listen -EA 0 | % { Get-CimInstance Win32_Process -Filter "ProcessId=$($_.OwningProcess)" } | ? { $_.CommandLine -like "*$PWD\.venv\*" } | % { Stop-Process -Id $_.ProcessId -Force }
```

You should see `{"ok":true,"version":"dev","db":"ok"}`; the log holds `team-tasks
starting: version=dev port=8101 ... bot_token=absent`, `BOT_TOKEN is empty: the Telegram
bot is off`, `no bot username`, `Uvicorn running on http://127.0.0.1:8101`. Before the
stop the human may open the link (the admin of an empty tracker). Stop only the listener
you started: the Windows line stops 8101's only if it runs this folder's `.venv`.
If not: no answer: wait 5 more seconds and ask again, then read `data/server.log`.
`address already in use` (or `10048`): 8101 is busy, skip the stop. Set `PORT=8102` and
`PUBLIC_URL=http://127.0.0.1:8102` in `.env`. Repeat `login-link`, use 8102 above.

### 3. The Railway project and service

Both (`<app-name>`: a short name, e.g. `product-tasks`):
```
railway init --name <app-name>
railway add --service tracker
railway link --project <app-name> --environment production --service tracker
railway status
```

You should see `railway status` name the project `<app-name>`, the environment
`production` and the service `tracker`.
If not: `init` stops on a workspace question or error: ask the human which Railway
workspace, then `railway init --name <app-name> --workspace "<workspace>"`. Not logged in:
the human runs `railway login`. The service is missing in `status`: run `link` again.

### 4. The volume (where the database lives)

Both:
```
railway volume add --mount-path /data
railway volume list
```

You should see one volume mounted at `/data`. The app keeps everything there:
`tasks.db`, `backups/`, `files/`, `avatars/`.
If not: run `railway status` first; the volume attaches to the linked service.

### 5. Variables

Pass each secret directly to the CLI. Stop on any error.

POSIX:
```
python3 -c "import secrets, shutil, subprocess; raise SystemExit(subprocess.run([shutil.which('railway'), 'variable', 'set', 'SECRET_KEY=' + secrets.token_urlsafe(32), '--skip-deploys']).returncode)"
python3 -c "import secrets, shutil, subprocess; raise SystemExit(subprocess.run([shutil.which('railway'), 'variable', 'set', 'BOT_WEBHOOK_SECRET=' + secrets.token_urlsafe(32), '--skip-deploys']).returncode)"
```
PowerShell:
```
py -3.13 -c "import secrets, shutil, subprocess; raise SystemExit(subprocess.run([shutil.which('railway'), 'variable', 'set', 'SECRET_KEY=' + secrets.token_urlsafe(32), '--skip-deploys']).returncode)"
py -3.13 -c "import secrets, shutil, subprocess; raise SystemExit(subprocess.run([shutil.which('railway'), 'variable', 'set', 'BOT_WEBHOOK_SECRET=' + secrets.token_urlsafe(32), '--skip-deploys']).returncode)"
```

Then the instance. Quote every `KEY=value` pair (PowerShell splits on a bare comma):

Both:
```
railway variable set "RAILWAY_RUN_UID=0" "PORT=8080" "TEAM_FILE=docs/TEAM.md" "APP_NAME=<ANSWER-1>" "TEAM_NAME=<ANSWER-2>" "TIMEZONE=<ANSWER-3>" "ADMIN_USERNAMES=<ANSWER-4>" --skip-deploys
```

Add `"SEED_BOARDS=<ANSWER-5>"`, `"TEAM_NAME_UK=..."` and `"TEAM_NAME_RU=..."` when given
(the same command, or another one with `--skip-deploys`). No double quotes inside a value.
**No admin username** (Ask, 4): leave the `ADMIN_USERNAMES` pair out. Then, in this
order: deploy (steps 6 to 8); the human sends `/whoami` to the bot, which answers
`Telegram id: <number>`; `railway variable set "ADMIN_TELEGRAM_IDS=<number>"` (it
redeploys; wait for step 8's `/health`); the human sends `/start`: they are the admin.
`RAILWAY_RUN_UID=0` is required: Railway mounts the volume as root, the image runs as a
plain user. See `.env.example` for app settings.

Check, printing names only (never the values):

POSIX:
```
railway variable list --kv | cut -d= -f1
```
PowerShell:
```
railway variable list --kv | ForEach-Object { ($_ -split "=", 2)[0] }
```

You should see `SECRET_KEY`, `BOT_WEBHOOK_SECRET` and the instance names among the lines
(Railway adds its own `RAILWAY_*` ones).
If not: `shutil.which` found no railway (a `NoneType` error): the CLI is not on PATH in
this terminal; open a new one. A name is missing: set it again.

### 6. The public address and the bot token

Both:
```
railway domain --port 8080
```

You should see an address like `https://<something>.up.railway.app`. Below,
`<address>` is it, with no slash at the end. Both:
```
railway variable set "PUBLIC_URL=<address>" --skip-deploys
```

Then ask the human, in these words: "On railway.com open the project `<app-name>`, the
service `tracker`, the tab **Variables**, **New Variable**. Name: `BOT_TOKEN`. Value: the
token from BotFather, nothing else (no spaces, no quotes). Add it. If a bar with
**Deploy** appears at the top, click **Deploy**: that saves it. Then tell me done."

Check (prints a number, never the token):

POSIX:
```
railway variable list --kv | grep -c "^BOT_TOKEN="
```
PowerShell:
```
(railway variable list --kv | Select-String "^BOT_TOKEN=").Count
```

You should see `1`.
If not: `0`: the change is not saved yet; ask the human to click **Deploy** on the bar
(the service `tracker`, not another one).

### 7. Deploy

Both:
```
railway up --ci
```

It uploads this folder (git-ignored files stay out), builds the `Dockerfile` and streams
the build log; the first deploy takes 3 to 6 minutes.
You should see exit code 0 (POSIX `echo $?`, PowerShell `$LASTEXITCODE`): the build is
done; the new container may still be starting, so step 8 waits for it.
If not: exit 1 is a failed build or start: `railway logs --build --latest -n 100` for the
build, `railway logs --latest -n 100` for the start; then Troubleshooting.

### 8. Check

The first line tries up to 24 times, 5 seconds after each failed check; a refusal or
Railway's error page meanwhile is a start in progress.

POSIX:
```
for i in $(seq 24); do curl -fsS <address>/health && break; sleep 5; done
railway logs --latest -n 100
curl -s -o /dev/null -w "%{http_code}\n" -X POST <address>/bot/webhook
```
PowerShell:
```
for ($i = 0; $i -lt 24; $i++) { curl.exe -fsS <address>/health; if ($LASTEXITCODE -eq 0) { break }; Start-Sleep 5 }
railway logs --latest -n 100
curl.exe -s -o NUL -w "%{http_code}\n" -X POST <address>/bot/webhook
```

You should see:
- `{"ok":true,"version":"<a commit or dev>","db":"ok"}`;
- in the log, in this order: `team-tasks starting: version=... port=8080 data_dir=/data
  bot_token=present ...`, `the bot is @<bot>`, `Telegram webhook set to
  <address>/bot/webhook`, then `bot command menu set: ...` four times (the default menu
  and en, uk, ru). The app sets the webhook itself at every start;
- `401` from the last line: the bot's door is open and wants Telegram's secret.

If not: Troubleshooting. A line starting `SECRET_KEY is not set` or `PUBLIC_URL is not
set` means step 5 or 6 missed it: set it (without `--skip-deploys`, which redeploys).

Optional, the human's click: the service's **Settings**, **Deploy**, **Healthcheck
Path** `/health` (Railway then switches to a new version only once it answers).

### 9. Hand over

Tell the human: "Open @<bot> in Telegram and press Start. Pick a language. The bot
answers that you are on the team and an admin. Then send /login for the site's link.
On railway.com, the service `tracker`, **Backups**: turn on a daily schedule (it keeps
the attached files; they are not in the app's own backups)."

You should see (the human tells you) `You are an admin: /approve, /allow and /admins
work for you.` within seconds, in the language they picked.
If not: Troubleshooting, "The bot is silent" or "The admin waits".

**Alternative to `railway up`: deploy from GitHub.** The human makes a private GitHub
repository and lets Railway's GitHub app see it; push this folder there. Step 3: `railway
add --repo <owner>/<repo>` instead of `--service tracker`; `railway status` lists the new
service's name: use it in `link --service` and wherever this README says `tracker`. A
first build may fail for lack of variables: ignore it. Step 7 is a push (each push
deploys); `railway redeploy` after a variable change.

## Troubleshooting

`railway logs --latest -n 200` shows the lines; plain `railway logs` keeps streaming
(stop it). Every fix that changes a variable: `railway variable set "NAME=value"` without
`--skip-deploys` (it redeploys), then check again (step 8).

| You see | Cause | Fix |
|---|---|---|
| `DATA_DIR folder /data cannot be created or written by this process (uid 10001)` and the start stops | `RAILWAY_RUN_UID=0` is missing | set it |
| `getMe failed (TelegramError)`, `could not set the Telegram webhook: Telegram setWebhook failed (401): Unauthorized` (or `404`) | `BOT_TOKEN` is wrong or has a space or quotes | the human pastes it again in **Variables** (step 6) and clicks **Deploy** |
| `BOT_TOKEN is empty: the Telegram bot is off` | no `BOT_TOKEN` | step 6, then `railway redeploy` |
| `BOT_WEBHOOK_SECRET is empty: webhook not set` | step 5 missed it | its step 5 line |
| `PUBLIC_URL is not https: webhook not set` or `PUBLIC_URL is not set` | `PUBLIC_URL` missing or `http://` | set it to `<address>` |
| `could not set the Telegram webhook: ... Bad Request: bad webhook ...` | `PUBLIC_URL` is not this service's address | compare with `railway domain`; set it |
| `/health` 503, `"db": "error"`; log `health: database check failed` | the database cannot be read | `railway volume list` (at `/data`), the first row; `railway redeploy` |
| Railway's page "Application failed to respond" | the start crashed, or the domain points at another port | the log's last lines; the domain's port must be 8080 (`railway domain --port 8080`) |
| `TIMEZONE: '...' is not a time zone this host knows` | a typo in `TIMEZONE` | an IANA name, e.g. `Europe/Warsaw` |
| The last line of step 8 prints `404` | the bot is off or `BOT_WEBHOOK_SECRET` is empty | the rows above |
| A **Deploy** bar in Railway after `--skip-deploys` | changes waiting | harmless: step 7 deploys them |

**The bot is silent on /start.** Check in order: step 8's three answers; the log has
`Telegram webhook set to` with exactly `<address>/bot/webhook`; the human writes to the
right bot (the one in `the bot is @<bot>`). After a fix, `railway redeploy` sets the
webhook again.

**The admin waits** (the bot asks for a phone number, then says it asked the admin).
`ADMIN_USERNAMES` did not match (a typo, a changed username). A username counts only at
a person's first contact, so fixing it does not help a linked account. The fix that
always works: the human sends `/whoami`, the bot answers `Telegram id: <number>`;

Both:
```
railway variable set "ADMIN_TELEGRAM_IDS=<number>"
```

(it redeploys), fix `ADMIN_USERNAMES` the same way; the human sends `/start` again.

**No Telegram username.** The admin: step 5, "No admin username". Teammates get in by
phone: `/allow +<phone>`.

## Run it: people, admins, stopping, backups

Admins work from the bot or, for more, from an agent kit (`/agents` in the bot; its CLI is
`node tasks.mjs`, Node 18.3 or newer). The admin's kit has these in its `README.md`, Admin.

| Task | How |
|---|---|
| Let someone in | bot: `/allow @username` or `/allow +<phone>` (country code); they press Start |
| Someone wrote before being allowed | bot: `/approve @username` (or the phone, or the Telegram id) |
| List the admins | bot: `/admins` |
| A second admin, who has not written to the bot yet | add the username to `ADMIN_USERNAMES` (comma list), redeploy; they press Start |
| A second admin, already in | kit: `node tasks.mjs role @username admin`; or `ADMIN_TELEGRAM_IDS` |
| Make an admin a member again | another admin's kit: `node tasks.mjs role @username member` (first take them out of `ADMIN_USERNAMES` / `ADMIN_TELEGRAM_IDS`: the server refuses while a variable names them) |
| Remove a person | take them out of the admin variables first; another admin's kit: `node tasks.mjs remove @username`, then the same with `--yes`; access and keys stop, their tasks keep their name |
| Everyone and who waits | kit: `node tasks.mjs people` |

Without a kit, `railway ssh` runs one command in the live container. It needs the
system `ssh` client and an SSH key registered with Railway (a first run asks to register
one, which a non-interactive shell cannot answer): `railway ssh keys add --key
~/.ssh/id_ed25519.pub --name tracker` (PowerShell `$HOME\.ssh\id_ed25519.pub`); no key
file: the human runs `ssh-keygen -t ed25519` once, Enter at each question. If it still
fails, the kit does people and roles (the table above).

Both:
```
railway ssh -- env DATA_DIR=<dir> python /app/scripts/admin.py list-users
railway ssh -- env DATA_DIR=<dir> python /app/scripts/admin.py set-role --user <id> --role admin
```

`<dir>`: the current `DATA_DIR` (`/data` until a restore). `list-users` prints one line
a person: id, name, @username, phone, `tg=` id, role, state. `set-role` prints `user <id>
is now admin`. It changes the role only: a person still `pending` needs `/approve` too.

**Stop.** `railway down --yes` removes the running deployment (the volume and the data
stay, the service stops using credit). Start again: `railway up --ci`.

**Roll back to the previous build.** The human, on railway.com: the service,
**Deployments**, the previous successful one, its three-dot menu, the rollback. The
database stays: an older build opens one a newer build migrated without refusing (it
skips what it does not know); if pages or `/health` fail after it, restore the manual
backup taken before the update (Update; Restore a backup). Which build runs: `railway
deployment list`; `/health`'s `version` is the commit only for a GitHub-connected
service (`dev` with `railway up`).

**Restore a backup.** The server writes a full image to `DATA_DIR/backups` at every
start and every night at 00:05 UTC (First hour, 7). Every
write since the image is lost and everyone signs in again. The image goes into a NEW
folder on the volume; the old one stays as the way back. Pick a fresh target (`<new>`, e.g. `2026-12-18`, again
`2026-12-18b`). `<image>`: a file the first line lists. Run each line (both):
```
railway ssh -- ls -l <dir>/backups
railway ssh -- env DATA_DIR=<dir> python /app/scripts/admin.py restore --image <dir>/backups/<image> --to /data/<new>/tasks.db
railway ssh -- mkdir -p <dir>/files <dir>/avatars
railway ssh -- cp -a <dir>/files <dir>/avatars /data/<new>/
railway variable set "DATA_DIR=/data/<new>"
```

You should see `restored: ...` with a count per table; after the redeploy the log's
`team-tasks starting:` line names `data_dir=/data/<new>` and `/health` answers
`"db":"ok"`. The `mkdir` line only makes empty folders where none exist. Back to the old
state: `railway variable set "DATA_DIR=<dir>"`. Without `railway ssh`, or a whole volume
with its files: the human, the service, **Backups**, the backup, **Restore**, then
**Deploy** on the bar.

## First hour for the admin

1. **Sign in.** Send `/login`, open the link and press "Sign in". On the site, start
   with "Get a sign-in link in Telegram".
2. **Boards.** An empty tracker greets you with "Create the first board": one field, one
   button. For the rest: the gear (**Settings**) at the top right, **Boards**: add,
   rename, order, tick "Team load" where you plan the week, delete an empty public one;
   or the admin's agent: `node tasks.mjs board add NAME`. A slug never changes.
3. **People.** `/allow` each teammate (the table above) and tell them to open the bot
   and press Start.
4. **Statuses.** All boards share Not Started, Working on it, Stuck, Done and Repeating.
   Use **+ New status** to open **Statuses**. Anyone can add one. Admins can rename or
   delete custom statuses and move their tasks.
5. **The team page.** The gear, **Team page**: who owns which board and the house rules
   for agents (bullets under `## Agent rules` become `get_contract` rules). It starts as
   `docs/TEAM.md`; replace its example people, Save. It lives in the database: no commit,
   no deploy, an update never touches it. Agents get it at their next kit or contract
   read; an agent with the admin's kit: `node tasks.mjs team set --file team.md`.
6. **Agents.** Each teammate sends `/agents` to the bot (or the gear, **Agent kit
   (zip)**) and gives the zip to their AI agent; it reads and writes tasks as that
   person. The zip holds their key: they keep it to themselves. Claude Code opened on the
   kit's folder asks once to approve the `team-tasks` server: the teammate clicks it,
   their agent cannot. Their machine needs Node 18.3 or newer only for the kit's CLI.
7. **Backups.** The app's images are the database as text, no files (megabytes):
   `BACKUPS_KEEP` nightly ones kept (30; lowered, the oldest go at the next start). The
   files: the volume backup (step 9).

## Update

New versions are plain commits in the upstream repository
`https://github.com/Arlllen/team-tasks-template` (private, branch `main`): reading it needs
a GitHub account with access, arranged by the people who handed you this software.
`Repository not found` or a login question: no access yet.

First a manual backup: the server's image of the day (`tasks-YYYY-MM-DD.json`) is
rewritten at every start after the migrations, so a broken update overwrites it; a
manual one (`manual-<time>.json`) is never overwritten or rotated. With the admin's kit
folder (`/agents`) at `<kit>`:

POSIX:
```
curl -s -X POST -H "Authorization: Bearer $(sed -n 's/.*"token": "\(.*\)".*/\1/p' "<kit>/tasks.config.json")" <address>/api/admin/backup
```
PowerShell:
```
$t = (Get-Content -LiteralPath "<kit>\tasks.config.json" -Raw | ConvertFrom-Json).token
Invoke-RestMethod -Method Post -Uri <address>/api/admin/backup -Headers @{ Authorization = "Bearer $t" }
```

You should see `{"file":"manual-...json"}` (PowerShell: `file` and the name). Then commit
anything of yours (`git status` lists nothing), and pull.

This folder is a clone of upstream (`git remote -v` shows it as `origin`). Both:
```
git pull --no-rebase origin main
railway up --ci
```

Your own repository on GitHub (the GitHub alternative): once
`git remote add upstream https://github.com/Arlllen/team-tasks-template.git`, then
`git pull --no-rebase upstream main` and `git push` (the push deploys).

No `.git` here (a zip): clone upstream into a new folder, run `railway link --project <app-name> --environment production --service tracker`
there, then `railway up --ci`.

The team page and Railway variables are not in the repository and stay. The database
moves to the new version by itself at start; step 8 checks it.

## Costs

Hobby, $5 a month, includes $5 of usage, enough for this service; the volume is $0.15
per GB a month (`FILES_QUOTA_MB`, default 200, caps attached files). Telegram is free.
