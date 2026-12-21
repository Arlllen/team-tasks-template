// Where a page lands (TT-28, UX round 1 F3) and what a view counts, pure: no DOM, no Vue, so
// tests/js/dashboard.test.mjs imports this file directly. The views are
// "My tasks" (the global list of what is assigned to me) and the boards.
import { mondayOf, partsOf } from './calendar.js';
import { dateOfStamp, isOverdue, todayIso } from './format.js';
import { HANDLE_RE } from './mention.js';
import { isClosed } from './statuses.js';
import { ownRows } from './tree.js';

// The global "My tasks" view sits in the board switcher; a board slug never
// starts with "@", so this value cannot collide with one.
export const MINE = '@mine';
// TT-39: "I asked", the second personal view: every task the person created,
// on every board (`created_by_me=1`), with no create row and no drag.
export const ASKED = '@asked';

// TT-39b, the owner's ruling (2026-09-24): the "I asked" view is one entity
// too many, the requester role already exists (the Author column, the person
// filter's "asked by" mode, `created_by_me=1` for agents). HIDDEN, the code
// kept: `true` brings back the pill and `?view=asked`; while it is off the
// switcher shows no pill and `?view=asked` (or a stored I asked) lands on
// My tasks, the address rewritten to `?view=mine`.
export const SHOW_ASKED_VIEW = false;

// The personal views the switcher offers, before the boards: My tasks, then
// I asked while SHOW_ASKED_VIEW is on.
export function personalViews({ asked = SHOW_ASKED_VIEW } = {}) {
  return asked ? [MINE, ASKED] : [MINE];
}

// The view the page may show: I asked falls back to My tasks while it is hidden.
export function shownView(view, { asked = SHOW_ASKED_VIEW } = {}) {
  return view === ASKED && !asked ? MINE : view;
}

// The two personal views list tasks from several boards: flat, pinned, with
// the Board column, never reordered (a board is the only place with an order).
export function isPersonal(view) {
  return view === MINE || view === ASKED;
}

// Whether a task belongs on a personal view: My tasks when I am among the
// assignees, I asked when I am its creator.
export function personalShows(view, task, meId) {
  if (meId === null || meId === undefined || !task) return false;
  if (view === MINE) return (task.assignees || []).some((person) => person.id === meId);
  if (view === ASKED) return Boolean(task.creator && task.creator.id === meId);
  return false;
}

// TT-36 (review MF1): whether My tasks' Open tab lists a task I am not on, as
// the frame of a piece of mine (docs/API.md, My tasks): an open parent with
// an open subtask of mine (`task.subtasks`, the detail's), or a piece of an
// open parent that is mine or has an open subtask of mine (`parent`: the
// parent's detail, read by the caller). The server's rule, from the details.
export function framedOnMine(task, { meId = null, parent = null } = {}) {
  if (meId === null || meId === undefined || !task) return false;
  const mine = (item) => (item.assignees || []).some((person) => person.id === meId);
  const openMine = (item) => !isClosed(item.status) && mine(item);
  const frames = (top) => Boolean(top) && !isClosed(top.status) && (top.subtasks || []).some(openMine);
  if (task.parent_id === null || task.parent_id === undefined) return frames(task);
  if (!parent || parent.id !== task.parent_id || isClosed(parent.status)) return false;
  return mine(parent) || frames(parent);
}

// The view a `?task=` link opens over. The person's view (`view`: the stored
// one, or the one the URL names) is kept when it lists the task: My tasks
// when I am among the assignees, or (TT-36, the Open tab) when the task is
// the frame of a piece of mine (`parent`: see `framedOnMine`), a board when
// it is the task's board. Else
// the task's own board. A link never rewrites the stored view; that is the
// caller's rule (store.js `init`). TT-33 (UX round 2, F2): the tab is the
// URL's (`tab`, from `tabFromUrl`), never the task's status: a Done task's
// link opens its drawer over the Open list the person was on (it used to
// flip the list to the Done tab, and a reload of the drawer after a Done did
// the same). `boards` guards against a task whose board is unknown here.
// TT-39: I asked is kept the same way, when I created the task.
export function landingView(task, { view, meId = null, boards = null, tab = 'open', parent = null } = {}) {
  const known = boards === null || boards.some((board) => board.slug === task.board);
  const framed = view === MINE && tab !== 'done' && framedOnMine(task, { meId, parent });
  const keep = isPersonal(view) && (personalShows(view, task, meId) || framed);
  let board = task.board; // the stored board, when it is the task's, IS the task's board
  if (keep) board = view;
  else if (!known) board = MINE;
  return { board, tab: tab === 'done' ? 'done' : 'open' };
}

// ---------------------------------------------------------------- the address and the history (TT-33, F1 / F2)

// The address of a place on the page: `?view=mine` or `?board=<slug>`, then
// `&tab=done` while the Done tab is on (nothing on Open), then `&task=<id>`
// while a task is open. `params` reads it back (`readPlace`).
export function viewSearch({ board, tab = 'open', task = null }) {
  const params = new URLSearchParams();
  if (board === MINE) params.set('view', 'mine');
  else if (board === ASKED) params.set('view', 'asked');
  else if (board) params.set('board', board);
  if (tab === 'done') params.set('tab', 'done');
  if (task !== null && task !== undefined) params.set('task', String(task));
  const text = params.toString();
  return text ? `?${text}` : '';
}

// The view an address names: `view=mine`, `view=asked` (TT-39; My tasks
// while I asked is hidden, TT-39b), else the `board` slug (null when there is none).
export function viewFromParams(params, { asked = SHOW_ASKED_VIEW } = {}) {
  const view = params.get('view');
  if (view === 'mine') return MINE;
  if (view === 'asked') return shownView(ASKED, { asked });
  return params.get('board');
}

// The tab a page opens on: the URL's alone (`tab=done`), else Open.
export function tabFromUrl(params) {
  return params.get('tab') === 'done' ? 'done' : 'open';
}

// The place an address names (a Back or a Forward lands on it): the board
// (`view=mine` = My tasks; an unknown board or none: My tasks), the tab and
// the task (null for none). `boards` are the slugs this page knows.
export function readPlace(params, { boards = null, asked = SHOW_ASKED_VIEW } = {}) {
  let board = viewFromParams(params, { asked });
  if (!board || (boards !== null && !isPersonal(board) && !boards.includes(board))) board = MINE;
  const raw = params.get('task');
  const task = raw && /^\d{1,18}$/.test(raw) ? Number(raw) : null;
  return { board, tab: tabFromUrl(params), task };
}

// TT-61: the destination a login card carries into the bot (`POST /auth/bot-link`):
// the address's place keys only, each as this page reads it (`board` as given, the
// server checks the slug; `view` mine / asked; `tab` done; `task` 1-18 digits), in
// the order the page writes them; everything else (`lang`, `poll`, a stray key) is
// left behind. null when no place is named: the button stays plain `?start=login`.
export function intendedPath(params) {
  const out = new URLSearchParams();
  const board = params.get('board');
  if (board) out.set('board', board);
  const view = params.get('view');
  if (view === 'mine' || view === 'asked') out.set('view', view);
  if (params.get('tab') === 'done') out.set('tab', 'done');
  const task = params.get('task');
  if (task && /^\d{1,18}$/.test(task)) out.set('task', task);
  const text = out.toString();
  return text ? `/?${text}` : null;
}

// The history entries the page makes. Opening a task (from a row, a card, the
// pieces list, the breadcrumb, a toast), a board switch and (TT-69, round 3
// F3) the Open / Done tab PUSH an entry, so Back undoes them (round 2: every
// URL change was a replace, and Back left the site); the filters, the search,
// the sort and a closed drawer REPLACE the current one. An entry the page pushed carries `{ tt: true, depth }`: `depth` is the
// number of task entries stacked on the list entry under it (0 on a list
// entry; 2 after opening a piece from its parent's drawer), which is how far
// a close goes back. The first entry (a fresh load, a deep link) is not the
// page's: its state is null.
function depthOf(state) {
  return state && state.tt && state.depth > 0 ? state.depth : 0;
}

// The state of a pushed entry: a task one deeper than where it was opened
// (a list entry is 0), a board switch a list entry again.
export function pushedState(current, { task = false } = {}) {
  return { tt: true, depth: task ? depthOf(current) + 1 : 0 };
}

// The state an entry keeps when its address is replaced: the page's mark
// stays; an address without a task is a list entry again (depth 0). The
// first entry stays the browser's (null).
export function replacedState(current, { task = false } = {}) {
  if (!current || !current.tt) return current ?? null;
  return { ...current, depth: task ? depthOf(current) : 0 };
}

// How a close leaves (the drawer's x, Escape, a click outside): back over
// the task entries the page pushed (`back` steps), so the list the task was
// opened from is the current entry again and Forward reopens the task; when
// the task entry is not the page's (a deep link opened fresh) the address is
// replaced by the list's (`back` 0), so a close never leaves the site. The
// phone's "‹ Back" is the browser's Back (`back` 1) whenever the entry is
// the page's (`oneStep`).
export function closeStep(current, { oneStep = false } = {}) {
  const depth = depthOf(current);
  if (!depth) return { back: 0 };
  return { back: oneStep ? 1 : depth };
}

// Where the focus goes after Back or Forward landed (TT-69, UX round 3 F3: it
// sat on BODY or on a node of the view the page left): 'drawer' when the entry
// opens a task (its head takes it, TT-28), 'tab' when the view (board or tab)
// changed (the view's selected tab, once its list is on the screen), 'row' when
// only a drawer closed (the row that opened it, TT-28 F15), null otherwise.
export function popFocus({ viewChanged = false, task = null, drawerWasOpen = false } = {}) {
  if (task !== null && task !== undefined) return 'drawer';
  if (viewChanged) return 'tab';
  return drawerWasOpen ? 'row' : null;
}

// ---------------------------------------------------------------- the poll that holds (TT-33, F3)

// A poll's new list is held while the person is touching the list: a text
// field or a select of the table, the phone list or a create row has the
// focus (`editing`), a menu is open, a row is being dragged, or a pointer
// went down less than POLL_HOLD_MS ago (a tap on its way: round 2, a
// colleague's new task pushed the list down 82 px under a teammate's thumb and they
// tapped the wrong task). The drawer's own refresh is not held.
export const POLL_HOLD_MS = 1500;

export function holdPoll({ editing = false, menu = false, dragging = false, sincePointerMs = Infinity } = {}) {
  return Boolean(editing || menu || dragging || sincePointerMs < POLL_HOLD_MS);
}

// The context line's freshness (TT-33 B4: "Updated 3 min ago · no connection")
// after a refresh cycle (TT-54, the external review's re-assessment): the list
// and, with a drawer open, that task's details. `list` / `detail`: 'ok' (the
// server answered), 'down' (the read could not reach it: network, 5xx), null
// (not read, or a failure said otherwise: a toast, a sign-out, a closed task);
// `detail` is 'unread' when a drawer is open but this cycle did not read its
// details. Either part down: "no connection", the age kept from the last cycle
// that read everything. The note clears only when the list is good and so are
// the details (or no drawer is open); a cycle that did not read the open
// task's details leaves a note standing. Nothing read: as it was.
export function syncAfter(sync, { list = null, detail = null } = {}, now = Date.now()) {
  if (list === 'down' || detail === 'down') return { ...sync, failed: true, checked: now };
  if (list !== 'ok') return sync;
  if (detail === 'unread' && sync.failed) return { ...sync, checked: now };
  return { at: now, failed: false, checked: now };
}

// When a held (or any polled) list is put on the screen, the element in
// focus, else the create row, keeps its place in the viewport: the page
// scrolls by how far the new rows moved it (px; 0 when it did not move).
export function keepY(before, after) {
  if (!Number.isFinite(before) || !Number.isFinite(after)) return 0;
  return Math.round(after - before);
}

// The rows of a new list that arrived from someone else (a colleague's
// task, the bot, an agent): not in the previous list and not created by this
// person. They get the "saved" flash, so a new row is seen, not felt.
export function arrivedIds(previous, fresh, meId = null) {
  const before = new Set((previous || []).map((task) => task.id));
  return (fresh || [])
    .filter((task) => !before.has(task.id) && !(meId !== null && task.creator && task.creator.id === meId))
    .map((task) => task.id);
}

// ---------------------------------------------------------------- two filters the team asked for (TT-33, F11)

// The status filter's "Overdue" (an Open-tab filter, not a status): an open
// task past its deadline. Its value in the select is OVERDUE.
export const OVERDUE = 'overdue';
// TT-69 (UX round 3, F2: "this week" existed on the Done tab only, 12 actions of
// three personas): "Due this week" and "Due next week", two more values of the
// Open tab's status select: an open task whose deadline falls Monday to Sunday of
// the current (next) week, local time, the Done tab's period rule (`mondayIso`).
export const DUE_WEEK = 'due-week';
export const DUE_NEXT = 'due-next';
// The select's options after Overdue: the value and its dictionary key.
export const DUE_OPTIONS = [
  { value: DUE_WEEK, label: 'filter.dueWeek' },
  { value: DUE_NEXT, label: 'filter.dueNext' },
];
// The status filter's values that ask "when" rather than "which status": an empty
// list under one of them alone says "nothing is due", not "the filters hide it".
export const WHEN_FILTERS = [OVERDUE, DUE_WEEK, DUE_NEXT];

// An open task due in the week `weeks` weeks from the one `now` is in (0: this week).
export function dueInWeek(task, weeks = 0, now = new Date()) {
  if (!task || !task.deadline || isClosed(task.status)) return false;
  return task.deadline >= mondayIso(now, weeks) && task.deadline < mondayIso(now, weeks + 1);
}

export function matchesStatus(task, status, now = new Date()) {
  if (!status) return true;
  if (status === OVERDUE) return isOverdue(task, now);
  if (status === DUE_WEEK) return dueInWeek(task, 0, now);
  if (status === DUE_NEXT) return dueInWeek(task, 1, now);
  return task.status === status;
}

// The Monday (local) of the week `now` is in, as YYYY-MM-DD, `weeks` weeks on.
export function mondayIso(now = new Date(), weeks = 0) {
  const monday = new Date(now.getFullYear(), now.getMonth(), now.getDate() - ((now.getDay() + 6) % 7) + 7 * weeks);
  return todayIso(monday);
}

// The Done tab's period select: any time (''), this week ('week'), last week
// ('last'); weeks start on Monday, local time, by the day the task was closed.
export const PERIODS = ['week', 'last'];

export function inPeriod(task, period, now = new Date()) {
  if (!period) return true;
  if (!task || !task.closed_at) return false;
  const day = dateOfStamp(task.closed_at);
  const from = mondayIso(now, period === 'last' ? -1 : 0);
  const to = mondayIso(now, period === 'last' ? 0 : 1);
  return day >= from && day < to;
}

// ---------------------------------------------------------------- the person filter (TT-39)

// The person filter has two modes: '' (the person is among the assignees, as
// before) and AUTHOR ("asked by": the person created the task).
export const AUTHOR = 'author';

export function personOn(task, id, by = '') {
  if (!id) return true;
  if (by === AUTHOR) return Boolean(task.creator && task.creator.id === id);
  return (task.assignees || []).some((who) => who.id === id);
}

// TT-93: who a board's task may go to, and who its pickers and @ suggestions offer: every
// user on a public board (or none named), the board's `assignable` (its viewers and the
// admin, GET /api/boards) on a private one.
export function boardPeople(users, board) {
  if (!board || !board.private || !Array.isArray(board.assignable)) return users || [];
  const allowed = new Set(board.assignable);
  return (users || []).filter((user) => allowed.has(user.id));
}

// TT-93: the @handles in a text that name a person who cannot see the private `board`, once
// each, as `@username` (the composer's line: they stay plain text and hear nothing).
export function unseenHandles(text, users, board) {
  if (!text || !board || !board.private || !Array.isArray(board.assignable)) return [];
  const allowed = new Set(board.assignable);
  const byHandle = new Map((users || []).filter((u) => u.username).map((u) => [u.username.toLowerCase(), u]));
  const found = [];
  for (const match of String(text).matchAll(HANDLE_RE)) {
    const person = byHandle.get(match[1].toLowerCase());
    const handle = person ? `@${person.username.toLowerCase()}` : null;
    if (person && !allowed.has(person.id) && !found.includes(handle)) found.push(handle);
  }
  return found;
}

// Who the filter offers (TT-39, external review U3: on a live board it
// offered one person while the rows showed five, the active users alone):
// the active users (`users`: TT-33's "Anna Sh. has no open tasks here"
// stays reachable) and everyone on the view's tasks, assignees and authors,
// the people who never opened the bot (`pending`) included, plus the person
// already chosen. One entry per id, in the order of `label`.
export function filterPeople(tasks, { users = [], selected = null, label = (person) => person.name || '', locale = 'en' } = {}) {
  const seen = new Map();
  const add = (person) => {
    if (person && person.id !== undefined && person.id !== null && !seen.has(person.id)) seen.set(person.id, person);
  };
  for (const user of users || []) add(user);
  for (const task of tasks || []) {
    for (const person of task.assignees || []) add(person);
    add(task.creator);
  }
  add(selected);
  const collator = new Intl.Collator(locale);
  return [...seen.values()].sort((a, b) => collator.compare(label(a), label(b)) || a.id - b.id);
}

// ---------------------------------------------------------------- honest counts (TT-33, F5)

// What "showing N" (or "Anna has N here") counts while a filter is on: the
// rows that match, of the tab's own kind: never a parent kept only as
// context for a matching piece (`context`, tree.js `filterFamilies`), never
// a Done piece shown under its open parent on the Open tab, never a frame
// row of My tasks (TT-36: `context: true`, someone else's part of the plan).
// `tasks` is the filtered list on the screen.
export function countShown(tasks, { context = new Set(), tab = 'open' } = {}) {
  const split = countShownSplit(tasks, { context, tab });
  return split.top + split.pieces;
}

// TT-69 (UX round 3, F9: "8 open · asked by Anna Kh.: 9" mixed his subtasks into a
// number that sits beside the board's top-level count): the same rows split into the
// top-level ones and the pieces, so a person's part of the line counts like the board
// ("asked by Anna Kh.: 6 · plus 3 subtasks").
export function countShownSplit(tasks, { context = new Set(), tab = 'open' } = {}) {
  const rows = (tasks || []).filter((task) => !context.has(task.id) && !task.context && (tab === 'done' ? isClosed(task.status) : !isClosed(task.status)));
  const pieces = rows.filter((task) => task.parent_id !== null && task.parent_id !== undefined).length;
  return { top: rows.length - pieces, pieces };
}

// What a personal view's context line counts ("My tasks · 9 open across 3
// boards"): my rows and the boards they are on, never a frame row (TT-36,
// review S3: `context: true`, the plan around my piece). `tasks` is the list.
export function personalCounts(tasks) {
  const own = ownRows(tasks);
  return { count: own.length, boards: new Set(own.map((task) => task.board)).size };
}

// A board's Done tab also lists the Done pieces of parents that are still
// open (under a muted context row): the line names them ("· plus 2
// subtasks", Monday's "24 tasks / 93 subitems"). `tasks` is the Done tab's list.
export function donePiecesOfOpenParents(tasks) {
  const listed = new Set((tasks || []).map((task) => task.id));
  return (tasks || []).filter((task) => task.parent_id !== null && task.parent_id !== undefined && !listed.has(task.parent_id)).length;
}

// Why an empty list is empty (app.js): the search found nothing ('search'),
// the person filter alone found nothing for that person ('person': their own
// sentence and "Show everyone"), the other filters ('filters'), or the view
// simply has nothing ('plain'). `selects`: a status, label or period filter.
// TT-69 (F2: an empty Overdue list "reads like an error"): the status filter
// alone on one of its "when" values (`status`: Overdue, Due this week, Due next
// week; no search, no person, no label or period: `otherSelects`) is 'when':
// "Nothing is overdue here." and "Show all", which clears the status alone.
export function emptyKind({ search = '', selects = false, person = false, searchHits = false, status = '', otherSelects = false } = {}) {
  if (!search && !person && !otherSelects && WHEN_FILTERS.includes(status)) return 'when';
  if (search && !((selects || person) && searchHits)) return 'search';
  if (person && !selects && !search) return 'person';
  if (selects || person) return 'filters';
  return 'plain';
}

// The overdue count of a view's context line (TT-28, the cheap half of the
// CMO's team view): the open tasks past their deadline. On a board the
// top-level tasks only, as the board's open count (a late piece is its
// parent's business); on My tasks (`mine`) every row of mine, pieces
// included, since each is a task assigned to me; never a frame row (TT-36:
// `context: true`, the plan around my piece). `tasks` is the Open tab's list.
export function countOverdue(tasks, { mine = false, now = new Date() } = {}) {
  return tasks.filter((task) => !task.context && (mine || !task.parent_id) && isOverdue(task, now)).length;
}

// ---------------------------------------------------------------- the team's load (TT-57)

// Whether the view shows the team's load (`GET /api/load`): a board the admin flagged
// (`load: true` in `GET /api/boards`, TT-104), never My tasks or I asked.
export function showsLoad(board, boards) {
  return Array.isArray(boards) && boards.some((item) => item.slug === board && item.load === true);
}

// TT-64 (owner, 2026-09-25 ~06:30 and ~06:40): the row shows a week, Monday to Sunday
// in Kyiv, the current one by default. The week the answer is for is `from` / `to`
// (its Monday and Sunday); the current week is the one of the answer's `today`, and
// only the current week carries the debt ("+5 earlier": open tasks due before it).
export function isCurrentWeek(from, today) {
  return Boolean(from) && Boolean(today) && from === mondayOf(today);
}

// The caption's dates: "22-28.09" (the month once when both days share it),
// "29.09-05.10", the year only when it is not the current year's ("22-28.09.2025",
// "29.12.2026-04.01.2027" seen in 2026 is "29.12-04.01.2027"). `today` gives the
// current year (the answer's own day; the browser's year before an answer).
export function weekText(from, to, today = '') {
  const a = partsOf(from);
  const b = partsOf(to);
  if (!a || !b) return '';
  const year = (partsOf(today) || { year: new Date().getFullYear() }).year;
  const two = (n) => String(n).padStart(2, '0');
  const tail = (p) => (p.year === year ? '' : `.${p.year}`);
  if (a.year === b.year) {
    const head = a.month === b.month ? two(a.day) : `${two(a.day)}.${two(a.month)}`;
    return `${head}-${two(b.day)}.${two(b.month)}${tail(b)}`;
  }
  return `${two(a.day)}.${two(a.month)}${tail(a)}-${two(b.day)}.${two(b.month)}${tail(b)}`;
}

// A chip's numbers: the fraction done of the week's total ("3/7": the tasks due in
// the week, any status), the late ones (open, due before today), and on the
// current week the debt (`earlier`).
export function loadChip(person, { current = false } = {}) {
  const open = Number(person && person.open) || 0;
  const done = Number(person && person.done) || 0;
  return {
    done,
    total: open + done,
    late: Number(person && person.overdue) || 0,
    earlier: current ? Number(person && person.earlier) || 0 : 0,
  };
}

// TT-70: a chip stacks its numbers in two lines when it has a second one to say: the
// name and the fraction first, then "2 late · +5 earlier" (the parts there are); a
// chip with nothing late and no debt is one line.
export function chipStacks(chip) {
  return Boolean(chip) && (chip.late > 0 || chip.earlier > 0);
}

// The row: a chip per person with something due in the week (or, on the current
// week, a debt), in the server's order (the most still open first, then the debt,
// then by name), then the people with nothing as muted names at the end ("Free:"),
// so "nobody is idle" is visible too.
export function loadRow(people, { current = false } = {}) {
  const list = Array.isArray(people) ? people : [];
  const busy = (person) => {
    const chip = loadChip(person, { current });
    return chip.total > 0 || chip.earlier > 0;
  };
  return { busy: list.filter(busy), idle: list.filter((person) => !busy(person)) };
}

// A deadline before the team's day (`today`, the answer's own, Kyiv): the
// popover's late marks agree with the chip's count, not the browser's day.
export function lateOn(deadline, today) {
  return Boolean(deadline) && Boolean(today) && deadline < today;
}

// A person's open tasks grouped by board, in the boards' order (`boards`, the
// switcher's list; a board it does not know goes last, under its slug), each
// group's tasks in the answer's own order (the board order).
export function loadGroups(tasks, boards = []) {
  const order = (boards || []).map((board) => board.slug);
  const groups = new Map();
  for (const task of tasks || []) {
    if (!groups.has(task.board)) groups.set(task.board, []);
    groups.get(task.board).push(task);
  }
  const rank = (slug) => (order.includes(slug) ? order.indexOf(slug) : order.length);
  return [...groups.entries()]
    .sort(([a], [b]) => rank(a) - rank(b))
    .map(([slug, list]) => ({ slug, name: ((boards || []).find((board) => board.slug === slug) || {}).name || slug, tasks: list }));
}

// TT-64: a chip's popover follows the week: on the current week the debt first (the
// open tasks due before it, by deadline), then the week's tasks by board (any status,
// each board's by deadline as the answer lists them), then the undated open tasks
// ("no date", muted), so none of them is lost. TT-70 (owner, 2026-09-25 ~15:30: "a
// separate classification when a task is in work"): before them all, on every week,
// the person's tasks in Working on it whatever their deadline (`working_tasks`), so a
// task in work due this week shows twice: in work now, and under its deadline. Each
// section: { kind: 'working' | 'earlier' | 'board' | 'undated', key, name (a
// board's), tasks }; an empty one is left out.
export function loadSections(person, boards = [], { current = false } = {}) {
  const sections = [];
  const working = (person && person.working_tasks) || [];
  if (working.length) sections.push({ kind: 'working', key: '@working', name: '', tasks: working });
  const earlier = (person && person.earlier_tasks) || [];
  if (current && earlier.length) sections.push({ kind: 'earlier', key: '@earlier', name: '', tasks: earlier });
  for (const group of loadGroups((person && person.tasks) || [], boards)) sections.push({ kind: 'board', key: group.slug, name: group.name, tasks: group.tasks });
  const undated = (person && person.undated_tasks) || [];
  if (undated.length) sections.push({ kind: 'undated', key: '@undated', name: '', tasks: undated });
  return sections;
}
