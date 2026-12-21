# tasks - team-tasks CLI

`tasks.mjs` and its modules in `lib/`: the command line client of the
team-tasks API (`docs/API.md`) for people in a terminal and for Claude Code
agents. Node >= 18.3, no dependencies, nothing to install.

The manual is the CLI itself: `node tasks.mjs --help` lists every command,
`node tasks.mjs COMMAND --help` explains one (the admin commands too). The
agent kit (the bot's `/agents`, the site's gear) ships the kit's own README,
rendered from `agent-kit/README.md.tmpl`, with the config lookup, every
command with an example, exit codes and safe writes. A change to a command or
a flag goes into its `--help` and into the kit's README
(`agent-kit/README.md.tmpl`); this file's two sections below are pinned by
the tests with the kit README's.

## In this repo

- `tasks.mjs` is the entry; `lib/` holds the code by area: `commands.mjs`
  (the command table and every help text), `commands_*.mjs` (read, write,
  order, files, find, status, admin, kit), `api.mjs` (the requests, the safe
  create, the JSON error), `args.mjs`, `config.mjs`, `dates.mjs`,
  `errors.mjs`, `format.mjs`.
- Tests: `node --test cli/test/`. They start a mock of the API on a random
  local port and run the real CLI against it; `TASKS_TODAY=YYYY-MM-DD` pins
  the "today" that `--deadline DD.MM` counts from. `cli/test/index.js`
  exists so that Node >= 21 takes the folder as the test target.
- The CLI's history, as its old README told it: `docs/archive/cli-README-2026-09.md`.

## Subtasks

A task can have subtasks: one level, same board; deleting a parent deletes its subtasks (`tasks delete 12` says what would go and the `--yes --shown S,C,F` line that deletes it unless that changed since). `tasks add "Banner 1080x1080" --parent 12` creates one under task 12, `tasks show 12` lists a task's subtasks (and on a subtask its parent), `tasks list --subtasks` shows the open ones indented under their parents; the rest: `tasks list --help`.

## End-to-end example

```
tasks boards
tasks add "Тест задача" --board other --description "Тест задача описание" --assignee "Тестовое лицо" --deadline 30.01.2030
tasks show 12
tasks update 12 --status "Working on it"
tasks comment 12 "Готово к проверке"
tasks done 12
tasks list --done
```

Here "Тестовое лицо" stands for a real teammate and 12 for the id `add` printed. A shell that garbles Cyrillic takes the comment from a UTF-8 file instead (the whole file, several lines too): `tasks comment 12 --text-file note.txt`.
