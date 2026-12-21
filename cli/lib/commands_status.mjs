// tasks CLI: the statuses (TT-38a) over /api/statuses. `statuses` (anyone): the list in
// its order; `--add NAME --color HUE [--closes]` adds one (the same name, colour and kind
// again is "already there"). `status NAME` (an admin's, in ADMIN_COMMANDS): --rename,
// --color, --top, --after NAME, --delete [--into NAME]; a member's token gets the
// server's 403 "admin role required" (exit 1). The server holds every rule (the name, the
// palette, the cap of 8, the five built-ins); a NAME here is found in GET /api/statuses
// in any case, and one that is not there is a usage error (exit 2, nothing sent).

import { listFrom, request } from './api.mjs';
import { ApiError, UsageError } from './errors.mjs';
import { BLANK, out, printJson, table } from './format.mjs';

// The minimal shape of a status in the server's answers.
const STATUS = { name: 'status', fields: { id: 'int', name: 'string' } };

function isObject(value) {
  return value !== null && typeof value === 'object' && !Array.isArray(value);
}

// A name as the server compares it: inner spaces collapsed, any case.
function fold(name) {
  return String(name).trim().split(/\s+/).join(' ').toLowerCase();
}

function kind(status) {
  return status.closes === true ? 'closes' : 'open';
}

function counted(n, word) {
  return `${n} ${word}${n === 1 ? '' : 's'}`;
}

async function readStatuses(ctx) {
  const data = await request(ctx.config(), 'GET', '/api/statuses');
  return { data, list: listFrom(data, 'statuses', STATUS) };
}

// The status NAME names in `list`, in any case; exit 2 when there is none.
function find(list, name, flag = 'NAME') {
  const hit = list.find((status) => fold(status.name) === fold(name));
  if (hit === undefined) {
    const known = list.map((status) => status.name).join(', ');
    throw new UsageError(`${flag}: no status is called "${name}" (the statuses: ${known})`);
  }
  return hit;
}

function statusTable(list) {
  const rows = list.map((s) => [s.name, kind(s), s.color, Number.isInteger(s.tasks) ? s.tasks : null, s.builtin === true ? 'yes' : BLANK]);
  // a custom row's empty BUILT-IN cell leaves no trailing spaces
  return table(['NAME', 'KIND', 'COLOUR', 'TASKS', 'BUILT-IN'], rows)
    .split('\n')
    .map((line) => line.trimEnd())
    .join('\n');
}

// "Waiting for review" (blue, open)
function described(status) {
  return `"${status.name}" (${status.color}, ${kind(status)})`;
}

// ---------------------------------------------------------------- statuses

// tasks statuses [--add NAME --color HUE [--closes]]
async function cmdStatuses(ctx) {
  const v = ctx.values;
  if (v.add === undefined) {
    if (v.color !== undefined || v.closes) throw new UsageError('--color and --closes go with --add NAME: e.g. tasks statuses --add "Waiting for review" --color blue');
    const { data, list } = await readStatuses(ctx);
    if (ctx.json) return printJson(data);
    return out(statusTable(list));
  }
  if (v.color === undefined) throw new UsageError('--add needs --color HUE, one of the 16 palette colours (e.g. blue, cool-gray)');
  const body = { name: v.add, color: v.color };
  if (v.closes) body.closes = true;
  const data = await request(ctx.config(), 'POST', '/api/statuses', { body });
  if (ctx.json) return printJson(data);
  const status = isObject(data) && isObject(data.status) ? data.status : { name: v.add, color: v.color, closes: v.closes === true };
  if (data.created === false) return out(`status ${described(status)} is already there`);
  out(`added status ${described(status)}: tasks list --status "${status.name}" lists its tasks`);
}

// ------------------------------------------------------------------- status

// tasks status NAME (--rename NEW | --color HUE | --top | --after NAME | --delete [--into NAME])
async function cmdStatus(ctx) {
  const v = ctx.values;
  const name = ctx.args[0];
  const moves = [v.top === true, v.after !== undefined].filter(Boolean).length;
  const edits = [v.rename !== undefined, v.color !== undefined, moves > 0].filter(Boolean).length;
  if (moves > 1) throw new UsageError('use either --top or --after NAME, not both');
  if (v.into !== undefined && !v.delete) throw new UsageError('--into NAME goes with --delete (the status its tasks move to)');
  if (v.delete && edits > 0) throw new UsageError('--delete takes no other change (only --into NAME)');
  if (!v.delete && edits === 0) {
    throw new UsageError('status NAME needs a change: --rename NEW, --color HUE, --top, --after NAME or --delete [--into NAME]');
  }
  const { list } = await readStatuses(ctx);
  const status = find(list, name);
  if (v.delete) return deleteStatus(ctx, list, status);
  const body = {};
  if (v.rename !== undefined) body.name = v.rename;
  if (v.color !== undefined) body.color = v.color;
  if (v.top) body.after = null;
  // review T4: the line names the status as stored, not as typed
  const after = v.after === undefined ? null : find(list, v.after, '--after');
  if (after !== null) body.after = after.id;
  const data = await request(ctx.config(), 'PATCH', `/api/statuses/${status.id}`, { body });
  if (ctx.json) return printJson(data);
  const now = isObject(data) && isObject(data.status) ? data.status : status;
  const done = [];
  if (v.rename !== undefined) done.push(`renamed to "${now.name}"${Number.isInteger(now.tasks) && now.tasks ? ` (its ${counted(now.tasks, 'task')} with it)` : ''}`);
  if (v.color !== undefined) done.push(`colour ${now.color}`);
  if (moves) {
    const order = (await readStatuses(ctx)).list.map((s) => s.name).join(', ');
    done.push(`${v.top ? 'moved to the top' : `moved after "${after.name}"`}; the order: ${order}`);
  }
  out(`status "${status.name}": ${done.join('; ')}`);
}

async function deleteStatus(ctx, list, status) {
  const query = new URLSearchParams();
  if (ctx.values.into !== undefined) query.set('into', String(find(list, ctx.values.into, '--into').id));
  let data;
  try {
    data = await request(ctx.config(), 'DELETE', `/api/statuses/${status.id}`, { query });
  } catch (err) {
    // The server's count in the CLI's words: the tasks need a status to move to.
    if (err instanceof ApiError && err.code === 'status_in_use' && isObject(err.body) && Number.isInteger(err.body.tasks)) {
      const n = err.body.tasks;
      throw new ApiError(
        err.code,
        `${counted(n, 'task')} ${n === 1 ? 'holds' : 'hold'} the status "${status.name}": nothing deleted; add --into NAME, the status they move to (tasks statuses lists them)`,
        { status: err.status, retryAfter: err.retryAfter, body: err.body },
      );
    }
    throw err;
  }
  if (ctx.json) return printJson(data);
  const into = isObject(data) && isObject(data.into) ? data.into : null;
  const moved = isObject(data) && Number.isInteger(data.moved) ? data.moved : 0;
  if (into === null || moved === 0) return out(`deleted status "${status.name}" (no task held it)`);
  out(`deleted status "${status.name}": its ${counted(moved, 'task')} ${moved === 1 ? 'is' : 'are'} "${into.name}" now (nobody was notified)`);
}

export {
  cmdStatus,
  cmdStatuses,
};
