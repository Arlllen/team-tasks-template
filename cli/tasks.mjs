#!/usr/bin/env node
// tasks - command line client for team-tasks, written against its HTTP API v1
// (Bearer token, JSON; docs/API.md in the source repo).
// The entry; the code is in lib/ next to it (TT-49): keep the folder together.
// Node >= 18.3 (node:util parseArgs), built-ins only, no colours.
// Exit codes: 0 ok, 1 API or network error, 2 usage or config error.
// With --json an error is one JSON object on stdout too (TT-42):
// {"ok": false, "code", "message", "retryable", "result_unknown"}.

import { parseArgs } from 'node:util';

import { errorJson, expectObject, listFrom, request, SHAPES } from './lib/api.mjs';
import { linkNotes } from './lib/args.mjs';
import { findCommand, GLOBAL_OPTIONS, mainHelp, OPTIONS, printHelp } from './lib/commands.mjs';
import { missingHint, resolveConfig } from './lib/config.mjs';
import { ApiError, NetworkError, UsageError } from './lib/errors.mjs';
import { printed, printJson } from './lib/format.mjs';

// --------------------------------------------------------------------- main

function argsBeforeTerminator(argv) {
  const end = argv.indexOf('--');
  return end === -1 ? argv : argv.slice(0, end);
}

// --json (TT-42): errors are JSON on stdout too. Read from the raw arguments, so
// that even a command line parseArgs refuses answers in JSON.
let jsonMode = false;

async function main(argv) {
  jsonMode = argsBeforeTerminator(argv).includes('--json');
  let parsed;
  try {
    parsed = parseArgs({ args: argv, options: OPTIONS, allowPositionals: true, strict: true });
  } catch (err) {
    const head = argsBeforeTerminator(argv);
    if (head.includes('--help') || head.includes('-h')) {
      return printHelp(head.find((a) => findCommand(a) !== undefined));
    }
    throw new UsageError(`${err.message} (see "tasks --help")`);
  }
  const { values, positionals } = parsed;
  const [name, ...args] = positionals;

  if (values.help) return printHelp(name);
  if (name === 'help') {
    if (args[0] !== undefined && findCommand(args[0]) === undefined) {
      throw new UsageError(`unknown command "${args[0]}" - run "tasks --help"`);
    }
    return printHelp(args[0]);
  }
  if (name === undefined) {
    process.stderr.write(`${mainHelp()}\n`);
    return 2;
  }
  // TT-68: a member's command, else an admin's (not in the main help, found all the same)
  const cmd = findCommand(name);
  if (cmd === undefined) throw new UsageError(`unknown command "${name}" - run "tasks --help"`);
  const allowed = new Set([...GLOBAL_OPTIONS, ...cmd.options]);
  for (const key of Object.keys(values)) {
    if (!allowed.has(key)) throw new UsageError(`${name} does not take --${key} - run "tasks ${name} --help"`);
  }
  // A variadic command takes its last positional one or more times; TT-20a: a command
  // with `optional: N` may leave out its last N (comment's TEXT with a --file; TT-79b:
  // update's IDs with --batch, which the command itself checks).
  const least = cmd.positionals.length - (cmd.optional ?? 0);
  const countOk = cmd.variadic ? args.length >= least : args.length >= least && args.length <= cmd.positionals.length;
  if (!countOk) {
    const names = cmd.positionals.map((p, i) => (i < least ? p : `[${p}]`));
    let want = cmd.positionals.length === 0 ? 'no arguments' : names.join(' ');
    if (cmd.variadic) want += ` [${cmd.positionals.at(-1)}...]`;
    throw new UsageError(`${name} expects ${want} (got ${args.length} arguments) - usage: tasks ${cmd.usage[0]}`);
  }

  let cfg = null;
  let people = null;
  let users = null;
  let caller = null;
  const ctx = {
    name,
    values,
    args,
    json: values.json === true,
    config() {
      if (cfg) return cfg;
      const resolved = resolveConfig(values, process.env);
      const hint = missingHint(resolved);
      if (hint) throw new UsageError(hint);
      cfg = {
        url: resolved.url.value,
        token: resolved.token.value,
        urlSource: resolved.url.source,
        tokenSource: resolved.token.source,
      };
      // TT-68 (item 9): a pasted task link of another server is taken by its id; say so
      for (const note of linkNotes(cfg.url)) process.stderr.write(`${note}\n`);
      return cfg;
    },
    // One GET /api/users for the whole command: the people a task can go to, and
    // (TT-60) everyone else in the tracker with the reason (`unassignable`).
    async users() {
      people ??= await request(ctx.config(), 'GET', '/api/users');
      users ??= listFrom(people, 'users', SHAPES.user);
      return users;
    },
    // TT-57 review MF1: `me` in a WHO is the caller, one GET /api/me for the whole command.
    async me() {
      caller ??= expectObject(await request(ctx.config(), 'GET', '/api/me'), SHAPES.user, 'GET /api/me');
      return caller;
    },
    async unassignable() {
      await ctx.users();
      const others = people && Array.isArray(people.unassignable) ? people.unassignable : [];
      return others.filter((u) => u !== null && typeof u === 'object' && Number.isInteger(u.id));
    },
  };
  await cmd.run(ctx);
  return 0;
}

process.stdout.on('error', (err) => {
  if (err.code === 'EPIPE') process.exit(0);
  throw err;
});

main(process.argv.slice(2)).then(
  (code) => {
    process.exitCode = code ?? 0;
  },
  (err) => {
    if (jsonMode && !printed) printJson(errorJson(err));
    if (err instanceof UsageError) {
      process.stderr.write(`error: ${err.message}\n`);
      process.exitCode = 2;
    } else if (err instanceof ApiError) {
      process.stderr.write(`error: ${err.code}: ${err.message}\n`);
      process.exitCode = 1;
    } else if (err instanceof NetworkError) {
      process.stderr.write(`error: cannot reach ${err.url}: ${err.message}\n`);
      process.exitCode = 1;
    } else {
      process.stderr.write(`error: internal: ${(err && err.stack) || err}\n`);
      process.exitCode = 1;
    }
    if (err && err.idempotencyKey && errorJson(err).result_unknown) {
      process.stderr.write(
        `the server may have done it: run the same command again with --idempotency-key ${err.idempotencyKey} ` +
          '(it creates nothing twice)\n',
      );
    }
  },
);
