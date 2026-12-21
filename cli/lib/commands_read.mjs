// tasks CLI: the reading commands: list (with its sorts), show, boards, labels,
// users, load, me, config.

import { expectObject, latestKit, listFrom, probeKit, request, SHAPES } from './api.mjs';
import { parseId, parseWho, readLine, resolvePerson } from './args.mjs';
import { kitStale, kitText, maskToken, missingHint, nonEmpty, readKit, resolveConfig } from './config.mjs';
import { deadlineText, kyivDay, mondayOf, parseDay, periodText, shiftDays } from './dates.mjs';
import { UsageError } from './errors.mjs';
import {
  assigneesShort,
  BLANK,
  commentCount,
  fieldBlock,
  formatTask,
  isSubtask,
  out,
  parentRef,
  personLong,
  personShort,
  printJson,
  subtaskCount,
  table,
} from './format.mjs';

// -------------------------------------------------------------------- sorts

// list --sort KEY [--desc]: a view sorted here, in the CLI; the board's order
// on the server stays as it is. The same rules as the dashboard's header sort.
// A task without the value (no deadline, nobody assigned) goes last in both
// directions; ties keep the order the server listed (the board order).
// TT-38a: `status` sorts by the statuses' order (GET /api/statuses, read only for
// that sort: `order`, name -> place); a name the list does not have goes after them.
const COLLATOR = new Intl.Collator(); // the CLI's locale (uk / ru / en aware)
const byText = (a, b) => COLLATOR.compare(a, b);
const SORTS = {
  title: { value: (t) => t.title, compare: byText },
  status: { value: (t, order) => (order.has(t.status) ? order.get(t.status) : order.size), compare: (a, b) => a - b },
  deadline: { value: (t) => (nonEmpty(t.deadline) ? t.deadline : null), compare: (a, b) => (a < b ? -1 : a > b ? 1 : 0) },
  assignee: { value: (t) => (t.assignees.length > 0 ? String(t.assignees[0].name ?? '') : null), compare: byText },
};

function parseSort(values) {
  if (values.sort === undefined) {
    if (values.desc) throw new UsageError('--desc goes with --sort: e.g. --sort deadline --desc');
    return null;
  }
  if (!Object.hasOwn(SORTS, values.sort)) {
    throw new UsageError(`--sort takes ${Object.keys(SORTS).join(', ')}; got "${values.sort}"`);
  }
  return { key: values.sort, desc: values.desc === true };
}

function sortTasks(tasks, { key, desc }, order = new Map()) {
  const { value, compare } = SORTS[key];
  const sign = desc ? -1 : 1;
  return tasks
    .map((task, index) => ({ task, index, v: value(task, order) }))
    .sort((x, y) => {
      if (x.v === null || y.v === null) {
        if (x.v === y.v) return x.index - y.index;
        return x.v === null ? 1 : -1;
      }
      return sign * compare(x.v, y.v) || x.index - y.index;
    })
    .map((entry) => entry.task);
}

// ----------------------------------------------------------------- commands

// TT-77: list's date filters and the REST parameters they send.
const SINCE_FLAGS = [
  ['created-since', 'created_since'],
  ['updated-since', 'updated_since'],
  ['closed-since', 'closed_since'],
];

async function cmdList(ctx) {
  const v = ctx.values;
  if (v.done && v.all) throw new UsageError('use either --done (only Done tasks) or --all (open and Done tasks), not both');
  if (v.board !== undefined && v.board.trim() === '') throw new UsageError('--board needs a board slug - run "tasks boards"');
  if (v.subtasks && v.parent !== undefined) {
    throw new UsageError('use either --subtasks (every task with its subtasks) or --parent ID (the subtasks of one task), not both');
  }
  const parentId = v.parent === undefined ? null : parseId(v.parent);
  const q = readLine(v.q, v['q-file'], '--q', '--q-file');
  const sort = parseSort(v);
  // TT-77: the REST filters, Kyiv days as find's --since takes them
  const closedSince = v['closed-since'] !== undefined;
  if (v.overdue && (v.done || closedSince)) {
    throw new UsageError('--overdue lists open tasks: leave out --done and --closed-since');
  }
  const since = SINCE_FLAGS.filter(([flag]) => v[flag] !== undefined).map(([flag, param]) => [param, parseDay(v[flag], `--${flag}`)]);
  const cfg = ctx.config();
  let board = v.board;
  // --parent: the API has no parent filter, so read the parent (an unknown id
  // is a not_found, not an empty list), then list its board with both levels.
  if (parentId !== null) board = (await readParent(cfg, parentId, v.board)).board;
  const query = new URLSearchParams();
  // No board = every board (docs/API.md); the table then names each task's board.
  const acrossBoards = board === undefined;
  if (!acrossBoards) query.set('board', board);
  if (v.status !== undefined) query.set('status', v.status);
  if (v.mine) query.set('assignee', 'me');
  if (v.involved) query.set('involved', 'me');
  if (v.asked) query.set('created_by_me', '1');
  if (v.label !== undefined) query.set('label', v.label);
  if (q !== undefined) query.set('q', q);
  if (v.done) query.set('only_done', '1');
  if (v.all) query.set('include_done', '1');
  // Top-level only is the API default; a person filter includes subtasks anyway.
  if (v.subtasks || parentId !== null) query.set('include_subtasks', '1');
  if (v.blocked) query.set('blocked', '1'); // TT-77: waiting for an open task
  if (v.overdue) query.set('overdue', '1');
  for (const [param, day] of since) query.set(param, day);
  const data = await request(cfg, 'GET', '/api/tasks', { query });
  let listed = listFrom(data, 'tasks', SHAPES.task);
  if (parentId !== null) listed = listed.filter((t) => t.parent_id === parentId);
  // TT-53: an open list lists open subtasks only. With include_subtasks the API sends an
  // open parent with ALL its subtasks, the Done ones too (the family rule, TT-17, for the
  // dashboard's Open tab), and an agent counting open work from these rows over-counted
  // (kit round 1). --all, --done and --status keep them; --parent is one task's
  // checklist, like show; the parent's SUBTASKS column still says done/total.
  const closedOnly = v.done === true || closedSince;
  const openOnly = v.subtasks === true && !v.all && !closedOnly && v.status === undefined;
  // TT-38a: a closed piece (Done, or a status that closes) has `closed_at`, the server's
  // invariant: no extra read.
  if (openOnly) listed = listed.filter((t) => !(isSubtask(t) && nonEmpty(t.closed_at)));
  const order = sort && sort.key === 'status' ? await statusOrder(cfg) : undefined;
  const tasks = sort ? sortTasks(listed, sort, order) : listed;
  if (ctx.json) return printJson(sort || parentId !== null || openOnly ? { ...data, tasks } : data);
  if (tasks.length === 0) return out('no tasks');
  // One parent's subtasks need no tree; a list sorted here or by closing time
  // (--done, --closed-since) has none to show.
  const mode = parentId !== null ? 'flat' : sort || closedOnly ? 'sorted' : 'tree';
  // TT-39: who asked, where the tasks are someone else's orders to me (--mine,
  // --involved); --asked lists my own orders, so its BY would be me on every row.
  const by = Boolean((v.mine || v.involved) && !v.asked);
  // TT-77: a closed list says the day each task closed (Kyiv)
  out(listTable(tasks, { acrossBoards, mode, by, closed: closedOnly }));
}

// The table of `list`. In board order ("tree") a subtask right under its
// parent (or under a sibling) is indented two spaces; any other subtask names
// its parent after the title, "(in #12 Landing)": its parent is not in the
// list (e.g. --mine) or the rows are "sorted" (--sort, --done). "flat" (one
// parent's subtasks) does neither. SUBTASKS (done/total) appears when a task
// has any. COMMENTS (TT-34, the dashboard's comment bubble) appears when a
// task has any: `c:3`, and nothing at all for a task with none. `people:
// false` (load --user, TT-57: one person's own tasks) drops ASSIGNEES. `closed`
// (TT-77: --done, --closed-since) adds CLOSED, the Kyiv day each task closed.
function listTable(tasks, { acrossBoards, mode, by = false, people = true, closed = false }) {
  const counts = tasks.some((t) => subtaskCount(t) > 0);
  const talk = tasks.some((t) => commentCount(t) > 0);
  let family = null; // the last top-level row: its subtasks follow it indented
  const rows = tasks.map((t) => {
    let id = String(t.id);
    let title = t.title;
    if (!isSubtask(t)) family = t.id;
    else if (mode === 'tree' && t.parent_id === family) id = `  ${id}`;
    else if (mode !== 'flat') title = `${title}  (in ${parentRef(t)})`;
    const total = subtaskCount(t);
    const count = total > 0 ? `${Number.isInteger(t.subtasks_done) ? t.subtasks_done : 0}/${total}` : null;
    return [
      id,
      ...(acrossBoards ? [t.board] : []),
      t.status,
      deadlineText(t.deadline),
      ...(closed ? [nonEmpty(t.closed_at) ? kyivDay(t.closed_at) : null] : []),
      ...(people ? [assigneesShort(t.assignees)] : []),
      ...(by ? [personShort(t.creator)] : []),
      ...(counts ? [count] : []),
      ...(talk ? [commentCount(t) > 0 ? `c:${commentCount(t)}` : BLANK] : []),
      title,
    ];
  });
  const headers = ['ID', ...(acrossBoards ? ['BOARD'] : []), 'STATUS', 'DEADLINE', ...(closed ? ['CLOSED'] : []), ...(people ? ['ASSIGNEES'] : []), ...(by ? ['BY'] : []), ...(counts ? ['SUBTASKS'] : []), ...(talk ? ['COMMENTS'] : []), 'TITLE'];
  return table(headers, rows);
}

// TT-38a: the statuses' order for --sort status, name -> place (one GET /api/statuses).
async function statusOrder(cfg) {
  const data = await request(cfg, 'GET', '/api/statuses');
  const list = listFrom(data, 'statuses', { name: 'status', fields: { id: 'int', name: 'string' } });
  return new Map(list.map((status, index) => [status.name, index]));
}

// The parent named by --parent (add, list): a top-level task, and on the board
// --board names when it is given. Both refusals are usage errors (exit 2).
async function readParent(cfg, id, board) {
  const path = `/api/tasks/${id}`;
  const parent = expectObject(await request(cfg, 'GET', path), SHAPES.task, `GET ${path}`);
  if (isSubtask(parent)) {
    throw new UsageError(`task #${id} is a subtask of #${parent.parent_id}; a subtask cannot have subtasks`);
  }
  if (board !== undefined && board !== parent.board) {
    throw new UsageError(`a subtask lives on its parent's board: task #${id} is on ${parent.board}, not ${board} (leave --board out)`);
  }
  return parent;
}

async function cmdShow(ctx) {
  const id = parseId(ctx.args[0]);
  const path = `/api/tasks/${id}`;
  const cfg = ctx.config();
  const task = expectObject(await request(cfg, 'GET', path), SHAPES.task, `GET ${path}`);
  if (task.subtasks !== undefined) listFrom(task, 'subtasks', SHAPES.task);
  if (ctx.json) return printJson(task);
  out(formatTask(task, { blockers: await blockerBriefs(cfg, task) }));
}

// TT-77: the tasks `task` waits for, with their titles and statuses (one batch read,
// GET /api/tasks?ids=...), for show's "blocked by" line; none: no request.
async function blockerBriefs(cfg, task) {
  const ids = Array.isArray(task.blocked_by) ? task.blocked_by.filter(Number.isInteger) : [];
  if (ids.length === 0) return [];
  const query = new URLSearchParams({ ids: ids.join(',') });
  return listFrom(await request(cfg, 'GET', '/api/tasks', { query }), 'tasks', SHAPES.task);
}

async function cmdBoards(ctx) {
  const data = await request(ctx.config(), 'GET', '/api/boards');
  const boards = listFrom(data, 'boards', SHAPES.board);
  if (ctx.json) return printJson(data);
  if (boards.length === 0) return out('no boards');
  out(table(['SLUG', 'NAME', 'OPEN'], boards.map((b) => [b.slug, b.name, b.open_count])));
}

// Labels are free text on tasks; the API has no list of them, so they are
// collected from every task (open and Done, subtasks included) of one board
// or of every board. Spellings that differ only in case stay apart: the
// point is to show how a label is written today.
async function cmdLabels(ctx) {
  const v = ctx.values;
  if (v.board !== undefined && v.board.trim() === '') throw new UsageError('--board needs a board slug - run "tasks boards"');
  const acrossBoards = v.board === undefined;
  const query = new URLSearchParams();
  if (!acrossBoards) query.set('board', v.board);
  query.set('include_done', '1');
  query.set('include_subtasks', '1');
  const tasks = listFrom(await request(ctx.config(), 'GET', '/api/tasks', { query }), 'tasks', SHAPES.task);
  const counts = new Map();
  for (const t of tasks) {
    if (!nonEmpty(t.label)) continue;
    const key = JSON.stringify([typeof t.board === 'string' ? t.board : null, t.label]);
    counts.set(key, (counts.get(key) ?? 0) + 1);
  }
  const order = (a, b) => (a < b ? -1 : a > b ? 1 : 0);
  const labels = [...counts]
    .map(([key, n]) => {
      const [board, label] = JSON.parse(key);
      return { board, label, tasks: n };
    })
    .sort(
      (a, b) =>
        order(a.board ?? '', b.board ?? '') || order(a.label.toLowerCase(), b.label.toLowerCase()) || order(a.label, b.label),
    );
  if (ctx.json) return printJson({ labels });
  if (labels.length === 0) return out('no labels');
  const board = (l) => (acrossBoards ? [l.board] : []);
  out(table([...(acrossBoards ? ['BOARD'] : []), 'LABEL', 'TASKS'], labels.map((l) => [...board(l), l.label, l.tasks])));
}

async function cmdUsers(ctx) {
  const data = await request(ctx.config(), 'GET', '/api/users');
  const users = listFrom(data, 'users', SHAPES.user);
  if (ctx.json) return printJson(data);
  if (users.length === 0) return out('no users');
  // TT-60: STATE says `pending` for a teammate who has not opened the bot yet
  // (assignable all the same); the people who cannot be assigned are not listed.
  const rows = users.map((u) => [u.id, u.username ? `@${u.username}` : null, u.name, u.role, u.state]);
  out(table(['ID', 'USERNAME', 'NAME', 'ROLE', 'STATE'], rows));
}

// TT-57, TT-64: the team's load (GET /api/load), who carries what, per week. The
// period: the current week by default (the server's, Kyiv), --week DATE (any day
// of the wanted week), --from DATE --to DATE, or --all (TT-57's timeless count of
// every open task). The first line names the period ("Week 21-27.09.2026 (this
// week)"), then one row per teammate in the server's order (the busiest first):
// OPEN, DONE and LATE of the tasks due in the period, EARLIER (open, due before
// it), NO-DATE (open, undated), then one column per board (its slug) with open/done
// there. --all: TT-57's table, OPEN, OVERDUE and the open count per board.
// --user WHO: that person's three groups instead (the period's tasks by deadline,
// the earlier ones, the undated ones; --all: their open tasks), each as list prints
// tasks, under a line naming the person (review MF1: a wrong match shows at once).
// `--user me` is the caller.
function loadPeriod(values) {
  const { week, from, to, all } = values;
  const dated = [week, from, to].some((value) => value !== undefined);
  if (all && dated) throw new UsageError('--all counts every open task, whatever the dates: leave out --week, --from and --to');
  if (week !== undefined && (from !== undefined || to !== undefined)) throw new UsageError('use either --week DATE or --from DATE --to DATE, not both');
  if ((from === undefined) !== (to === undefined)) throw new UsageError('--from and --to go together (both days included)');
  const query = new URLSearchParams();
  if (all) query.set('all', '1');
  if (week !== undefined) {
    const monday = mondayOf(parseDay(week, '--week'));
    query.set('from', monday);
    query.set('to', shiftDays(monday, 6));
  }
  if (from !== undefined) {
    const [start, end] = [parseDay(from, '--from'), parseDay(to, '--to')];
    if (end < start) throw new UsageError(`--to ${to} is before --from ${from}`);
    query.set('from', start);
    query.set('to', end);
  }
  return query;
}

// "Week 21-27.09.2026 (this week)", "Period 01-30.09.2026", "All open tasks, any deadline".
function periodLine(data) {
  if (typeof data.from !== 'string' || typeof data.to !== 'string') return 'All open tasks, any deadline';
  const week = mondayOf(data.from) === data.from && shiftDays(data.from, 6) === data.to;
  if (!week) return `Period ${periodText(data.from, data.to)}`;
  const now = typeof data.today === 'string' && data.from <= data.today && data.today <= data.to;
  return `Week ${periodText(data.from, data.to)}${now ? ' (this week)' : ''}`;
}

function boardCell(person, slug, pick) {
  return pick(person.boards.find((board) => board.slug === slug) || { open: 0, done: 0, overdue: 0 });
}

function personGroups(data, person) {
  const until = deadlineText(data.from);
  const groups = [
    [`Due ${periodText(data.from, data.to)}`, person.tasks, 'sorted'],
    [`Earlier (open, due before ${until})`, person.earlier_tasks || [], 'sorted'],
    ['No date (open)', person.undated_tasks || [], 'tree'],
  ];
  const lines = [];
  for (const [title, tasks, mode] of groups) {
    lines.push(`${title}: ${tasks.length}`);
    if (tasks.length) lines.push(listTable(tasks, { acrossBoards: true, mode, people: false }));
  }
  return lines;
}

async function cmdLoad(ctx) {
  const who = ctx.values.user === undefined ? null : parseWho(ctx.values.user);
  const query = loadPeriod(ctx.values);
  const timeless = query.has('all');
  const data = await request(ctx.config(), 'GET', '/api/load', { query });
  const people = listFrom(data, 'people', SHAPES.load);
  if (who === null) {
    if (ctx.json) return printJson(data);
    if (people.length === 0) return out([periodLine(data), 'nobody in the team'].join('\n'));
    const slugs = people[0].boards.map((board) => board.slug);
    if (timeless) {
      const rows = people.map((p) => [personShort(p), p.open, p.overdue, ...slugs.map((slug) => boardCell(p, slug, (b) => b.open))]);
      return out([periodLine(data), table(['PERSON', 'OPEN', 'OVERDUE', ...slugs], rows)].join('\n'));
    }
    const rows = people.map((p) => [
      personShort(p),
      p.open,
      p.done,
      p.overdue,
      p.earlier,
      p.no_deadline,
      ...slugs.map((slug) => boardCell(p, slug, (b) => `${b.open}/${b.done}`)),
    ]);
    return out([periodLine(data), table(['PERSON', 'OPEN', 'DONE', 'LATE', 'EARLIER', 'NO-DATE', ...slugs], rows)].join('\n'));
  }
  const id = await resolvePerson(ctx, who);
  const person = people.find((p) => p.id === id);
  if (!person) throw new UsageError(`user ${id} is not in the team - run "tasks users"`);
  if (ctx.json) return printJson(timeless ? { today: data.today, person } : { today: data.today, from: data.from, to: data.to, person });
  if (timeless) {
    const head = `${personLong(person)}: ${person.open} open, ${person.overdue} overdue (all open tasks, any deadline)`;
    if (person.tasks.length === 0) return out([head, 'no tasks'].join('\n'));
    return out([head, listTable(person.tasks, { acrossBoards: true, mode: 'tree', people: false })].join('\n'));
  }
  const head =
    `${personLong(person)}, ${periodLine(data).replace(/^Week/, 'week').replace(/^Period/, 'period')}: ` +
    `${person.open + person.done} due (${person.done} done, ${person.open} open, ${person.overdue} late), ` +
    `${person.earlier} earlier, ${person.no_deadline} with no date`;
  out([head, ...personGroups(data, person)].join('\n'));
}

async function cmdMe(ctx) {
  const cfg = ctx.config();
  const me = expectObject(await request(cfg, 'GET', '/api/me'), SHAPES.user, 'GET /api/me');
  if (ctx.json) return printJson(me);
  // TT-58: a kit's version against the server's (`kit_latest`, else the header)
  const kit = readKit();
  const latest = Number.isInteger(me.kit_latest) ? me.kit_latest : latestKit();
  out(
    fieldBlock([
      ['id', me.id],
      ['name', me.name],
      ['username', me.username ? `@${me.username}` : null],
      ['role', me.role],
      ['state', me.state],
      // where this answer came from (TT-41): "(tasks.config.json next to the CLI)"
      ['url', `${cfg.url}  (${cfg.urlSource})`],
      ['token', `${maskToken(cfg.token)}  (${cfg.tokenSource})`],
      ...(kit.found ? [['kit', kitText(kit.version, latest)]] : []),
    ]),
  );
}

async function cmdConfig(ctx) {
  const cfg = resolveConfig(ctx.values, process.env, { alwaysReadFile: true });
  const token = cfg.token.value === null ? null : maskToken(cfg.token.value);
  // TT-58: a kit's version; the server's is asked only for a kit, and only with a url
  const kit = readKit();
  const latest = kit.found && cfg.url.value !== null ? await probeKit(cfg.url.value) : null;
  if (ctx.json) {
    printJson({
      url: cfg.url.value,
      url_source: cfg.url.source,
      token,
      token_source: cfg.token.source,
      config_file: cfg.file,
      config_file_found: cfg.fileFound,
      config_files: cfg.files.map((file) => ({ path: file.path, found: file.found, token: file.token })),
      kit: kit.found ? { yours: kit.version, latest, stale: latest === null ? null : kitStale(kit.version, latest) } : null,
    });
  } else {
    const show = (value, source) => (value === null ? '(not set)' : `${value}  (${source})`);
    const state = (file) => (!file.found ? 'not found' : file.token ? 'found' : 'found, no token');
    out(
      fieldBlock([
        ['url', show(cfg.url.value, cfg.url.source)],
        ['token', show(token, cfg.token.source)],
        ...cfg.files.map((file) => ['file', `${file.path}  (${state(file)})`]),
        ...(kit.found ? [['kit', kitText(kit.version, latest)]] : []),
      ]),
    );
  }
  const hint = missingHint(cfg);
  if (hint) throw new UsageError(hint);
}

export {
  cmdBoards,
  cmdConfig,
  cmdLabels,
  cmdList,
  cmdLoad,
  cmdMe,
  cmdShow,
  cmdUsers,
  readParent,
};
