// Who and what the view shows: people and names, the filters, the header sort in
// force and the rows on the screen (TT-48: part of store.js).
import { matchesSearch, nameLabels, shortName } from '../format.js';
import { sortTasks, urgencyOrder } from '../order.js';
import { isClosed } from '../statuses.js';
import { buildRows, filterFamilies, isFrame, isSubtask, ownRows, parentsOfMine, rowTasks } from '../tree.js';
import { ASKED, boardPeople, countOverdue, countShown, countShownSplit, filterPeople, inPeriod, isPersonal, matchesStatus, MINE, personalShows, personOn } from '../views.js';
import { showAuthor } from './layout.js';
import { store } from './state.js';

// ---------------------------------------------------------------- helpers

export function reducedMotion() {
  return window.matchMedia('(prefers-reduced-motion: reduce)').matches;
}

// A duration token from tokens.css in milliseconds ("900ms" or "0.9s").
export function cssMs(name, fallback) {
  const raw = window.getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  const match = /^(-?[\d.]+)(ms|s)?$/.exec(raw);
  if (!match) return fallback;
  const value = Number(match[1]);
  return match[2] === 's' ? value * 1000 : value;
}

// The board with this slug as GET /api/boards gave it, or null.
export function boardOf(slug) {
  return store.boards.find((item) => item.slug === slug) || null;
}

export function boardName(slug) {
  const board = store.boards.find((item) => item.slug === slug);
  return board ? board.name : slug || '';
}

export function userById(id) {
  return store.users.find((user) => user.id === id) || null;
}

// TT-39 (U3): a person the lists show, active or not (the person filter's choice).
export function personById(id) {
  return userById(id) || store.people[id] || null;
}

// The person filter's mode in force: "asked by" means nothing on I asked
// (every task there is mine), so that view filters by the assignees alone.
export function filterBy() {
  return store.board === ASKED ? '' : store.filters.by;
}

// Who the person filter offers (TT-39, U3; views.js `filterPeople`): the
// active users and everyone on this view's tasks (assignees, authors, pending
// people), plus the person chosen.
export function filterOptions() {
  const chosen = store.filters.assignee ? personById(Number(store.filters.assignee)) : null;
  const users = boardPeople(store.users, boardOf(store.board)); // TT-93: a private board's people
  return filterPeople(ownTasks(), { users, selected: chosen, label: personName, locale: store.lang });
}

// The view's own rows: on My tasks the frame rows (TT-36: a parent or a piece I
// am not on, `context: true`) are the plan around my piece, not my tasks, so the
// counts, the filters' choices and the search's hits leave them out.
export function ownTasks() {
  return ownRows(store.tasks);
}

// TT-39 (U3): the people on the lists that are not active users (imported,
// `pending`), so the filter, the context line and the names know them; the
// labels are recomputed over everyone, so "Anna Kh." holds across the two.
function rememberPeople(tasks) {
  let added = false;
  for (const task of tasks) {
    for (const person of [...(task.assignees || []), task.creator]) {
      if (!person || store.people[person.id] || userById(person.id)) continue;
      store.people[person.id] = { id: person.id, name: person.name || '', username: person.username ?? null, has_avatar: person.has_avatar };
      added = true;
    }
  }
  if (added) store.labels = nameLabels([...store.users, ...Object.values(store.people)]);
}

// The name a person carries everywhere on the board ("Anna Kh." when two
// people share a first name).
export function personName(person) {
  if (!person) return '';
  return store.labels[person.id] || shortName(person.name);
}

// My tasks lists several boards, so it shows the Board column and the board
// picker in the create row; I asked (TT-39) shows the Board column too (and
// has no create row).
export function isMine() {
  return isPersonal(store.board);
}

// TT-39: the "I asked" view is on.
export function isAsked() {
  return store.board === ASKED;
}

function viewKey() {
  return `${store.board}|${store.tab}`;
}

// Whether the rows nest (a subtask under its parent): a board, and since TT-36
// the Open tab of My tasks (the plan around my piece); My tasks' Done tab and
// I asked stay flat, a subtask with its parent's title.
export function nests() {
  return !isPersonal(store.board) || (store.board === MINE && store.tab === 'open');
}

// TT-36: My tasks' Open tab is in the order of urgency (order.js `urgencyOrder`)
// while no header sort is on.
export function byUrgency() {
  return store.board === MINE && store.tab === 'open';
}

// What the view asks the server for. My tasks: my tasks on every board (the
// person filter brings my subtasks by itself); its Open tab (TT-36) asks
// `mine=1&include_subtasks=1`, which adds the frame of my subtasks (the parent
// I am not on and the others' pieces, `context: true`), its Done tab my Done
// rows alone, flat, as before. A board: both levels
// (`include_subtasks=1`, TT-17). On the Open tab the server lists the open
// top-level tasks with ALL their subtasks, so a Done subtask stays under its
// open parent, rendered as done, and an open subtask of a Done parent comes
// under a muted context row (docs/API.md, Subtasks; review of TT-17, MF1: the
// tab used to download the board's whole Done history and trim it here). The
// Done tab lists what is Done on both levels.
function listParams(tab = store.tab) {
  const params = {};
  if (store.board === MINE && tab === 'done') params.assignee = 'me';
  else if (store.board === MINE) Object.assign(params, { mine: 1, include_subtasks: 1 });
  else if (store.board === ASKED) params.created_by_me = 1;
  else if (store.board) {
    params.board = store.board;
    params.include_subtasks = 1;
  }
  if (tab === 'done') params.only_done = 1;
  return params;
}

// A subtask that stays on the screen after it is Done: the Open tab of a board
// keeps it under its open parent (TT-17), so it must not fold away. TT-36
// (review S1): so does My tasks' Open tab for a piece I am not on (a part of
// the frame: the others' Done pieces stay under a listed parent); a piece of
// mine leaves for the Done tab.
function staysListed(task) {
  if (!task || !isSubtask(task) || store.tab === 'done') return false;
  if (store.board === MINE) {
    if (personalShows(MINE, task, store.me ? store.me.id : null)) return false;
  } else if (isPersonal(store.board)) {
    return false;
  }
  return store.tasks.some((item) => item.id === task.parent_id && !isClosed(item.status));
}

// The task fields of a Task + comments + events object.
function taskFields(task) {
  const { comments, events, ...rest } = task;
  return rest;
}

function rememberLabels(tasks) {
  const seen = new Map(store.labelsSeen.map((label) => [label.toLocaleLowerCase(), label]));
  for (const task of tasks) {
    const label = (task.label || '').trim();
    if (label && !seen.has(label.toLocaleLowerCase())) seen.set(label.toLocaleLowerCase(), label);
  }
  store.labelsSeen = [...seen.values()].sort((a, b) => a.localeCompare(b));
}

// `search: false` asks about the three selects alone (the empty row, review of TT-28, S2);
// `person: false` leaves the person filter out too (TT-33, F5d).
export function filtersActive({ search = true, person = true } = {}) {
  const f = store.filters;
  const period = store.tab === 'done' && f.period; // TT-33 (F11): the Done tab's period select
  return Boolean(f.status || period || f.label || (person && f.assignee) || (search && f.q.trim()));
}

// The board's name is searched on My tasks, where the tasks come from several
// boards; on a board every task carries the same name and a hit would open
// every parent for nothing.
function searchOptions() {
  return { boardName: isPersonal(store.board) ? boardName : undefined };
}

// Whether the search alone finds a task of this view (review of TT-28, S2): an
// empty list with such hits is the selects' doing, not the search's.
export function searchHasHits(q) {
  const search = searchOptions();
  return ownTasks().some((task) => matchesSearch(task, q, search));
}

// The two ways back from an empty list (TT-28, UX round 1 F5): the search
// alone, or the three selects.
export function clearSearch() {
  store.filters.q = '';
}

export function clearFilters() {
  Object.assign(store.filters, { status: '', period: '', label: '', assignee: '', by: '' });
}

// "Show everyone" (TT-33, F5): the person filter alone emptied the list; only it is cleared.
export function clearPerson() {
  store.filters.assignee = '';
  store.filters.by = '';
}

// "Show all" (TT-69, F2): the status filter's "when" value alone emptied the list; only it is cleared.
export function clearStatus() {
  store.filters.status = '';
}

// The open tasks of the view that are past their deadline (TT-28, the cheap
// half of the CMO's team view: the count in every context line). On a board
// the top-level tasks, as the board's open count; on My tasks every row.
export function overdueCount() {
  if (store.tab !== 'open' || !store.listReady) return 0;
  return countOverdue(store.tasks, { mine: isPersonal(store.board) });
}

// The header sort that applies right now (TT-26): the stored choice, unless
// its column is not on the screen (Label folds away on a narrow desktop, Board
// exists on My tasks only, the date column is the deadline on Open and the
// closing day on Done, TT-28) or the page is the phone list, which has no headers.
export function activeSort() {
  const sort = store.sort;
  if (!sort || store.phone) return null;
  if (sort.key === 'label' && store.narrow) return null;
  if (sort.key === 'author' && !showAuthor()) return null;
  if (sort.key === 'board' && (!isPersonal(store.board) || store.narrow)) return null;
  if (sort.key === 'closed' && store.tab !== 'done') return null;
  if (sort.key === 'deadline' && store.tab === 'done') return null;
  // TT-33 (F10): every row of the Done tab has the same status; the remembered choice waits for Open.
  if (sort.key === 'status' && store.tab === 'done') return null;
  return sort;
}

// The rows on screen (TT-17: `visibleRows`, the table's and the phone list's
// rows; `visibleTasks`, the tasks among them in that order): the view's list
// through the filters (a parent also survives when one of its subtasks
// matches, and is then forced open), in the header sort when one is on
// (TT-26; ties and empty values as the CLI sorts them; subtasks are sorted
// among their siblings, since the tree is rebuilt from the sorted list), the
// tasks created in this view since it opened kept at the bottom of their
// level (TT-25, owner: a new task appears just above the create row; on a
// board in its own order the server already lists them last, and a row that
// was dragged must stay where it was dropped, so the pinning applies only to
// My tasks and to a sorted view), plus the rows that are still celebrating (a
// Done row keeps its place until it folds away). A board nests: a parent,
// its subtasks under it when it is expanded, an "Add subtask" row last on the
// Open tab; My tasks' Done tab lists every task flat (a subtask with its
// parent's title). TT-36: My tasks' Open tab nests too, with the frame of my
// pieces (never a match of a filter itself: a frame parent stays while a piece
// of mine under it matches), in the order of urgency while no header sort is
// on; a frame row that the re-fetch after my Done dropped stays while that
// piece folds away (`riding`: the frame row's id -> the piece's celebration).
function flatList() {
  const f = store.filters;
  const person = Number(f.assignee) || 0;
  const search = searchOptions();
  const now = new Date();
  const mine = store.board === MINE;
  const matches = (task) =>
    !(mine && isFrame(task)) &&
    matchesStatus(task, f.status, now) &&
    (store.tab !== 'done' || inPeriod(task, f.period, now)) &&
    (!f.label || (task.label || '') === f.label) &&
    personOn(task, person, filterBy()) &&
    matchesSearch(task, f.q, search);
  const { tasks: shown, forced, context } = filterFamilies(store.tasks, matches, { active: filtersActive() });
  const sort = activeSort();
  const pinned = isPersonal(store.board) || Boolean(sort);
  // A row that is celebrating keeps the place it had when it turned Done: it is
  // kept out of the sort and out of the recent tail and put back at its recorded
  // index below, as the ghosts are (review of TT-26B, MF3: under a Status sort
  // the optimistic Done sent it to the other end for the length of the PATCH).
  // The index is a place in THIS list (subtasks of collapsed parents included),
  // never a screen index: `flatIndex` records it, this puts it back.
  const celebrating = (task) => task.id in store.celebrating;
  // One row per id, whatever store.recent holds (SQLite reuses a freed id: review of TT-25, MF2).
  const recent = pinned ? [...new Set(store.recent)].filter((id) => !(id in store.celebrating)) : [];
  const body = shown.filter((task) => !recent.includes(task.id) && !celebrating(task));
  let sorted = body;
  if (sort) sorted = sortTasks(body, sort, { locale: store.lang, boardName });
  else if (byUrgency()) sorted = urgencyOrder(body);
  const tail = recent.map((id) => shown.find((task) => task.id === id)).filter(Boolean);
  const list = [...sorted, ...tail];
  const listed = (id) => list.some((task) => task.id === id);
  const ghosts = [];
  const riding = new Map();
  for (const entry of Object.values(store.celebrating)) {
    if (!listed(entry.snapshot.id)) ghosts.push(entry);
    for (const kept of entry.frame || []) {
      if (listed(kept.snapshot.id) || riding.has(kept.snapshot.id)) continue;
      riding.set(kept.snapshot.id, entry);
      ghosts.push(kept);
    }
  }
  ghosts.sort((a, b) => a.index - b.index);
  for (const ghost of ghosts) list.splice(Math.min(ghost.index, list.length), 0, ghost.snapshot);
  return { list, forced, context, riding };
}

// Where a task stands in the flat list (the index a celebrating row is put back at).
function flatIndex(id) {
  return flatList().list.findIndex((task) => task.id === id);
}

// TT-36: the frame rows of the family `parentId` on My tasks (the parent I am
// not on, the others' pieces) with their places in the flat list: a Done of
// my last open piece there makes the re-fetch drop them, and they stay on the
// screen until that piece has folded away (celebrate.js).
function frameOf(parentId) {
  if (store.board !== MINE) return [];
  const frame = [];
  flatList().list.forEach((task, index) => {
    if (isFrame(task) && (task.id === parentId || task.parent_id === parentId)) frame.push({ snapshot: { ...task }, index });
  });
  return frame;
}

// Whether a parent's pieces are shown (TT-17): the person's choice; on My
// tasks (TT-36) a parent with a piece of mine in the list (`mine`: tree.js
// `parentsOfMine`) is open until it is closed, a choice being remembered
// either way (view.js `setExpanded`).
function parentOpen(id, mine = null) {
  if (store.collapsed[id]) return false;
  if (store.expanded[id]) return true;
  if (store.board !== MINE) return false;
  return (mine || parentsOfMine(flatList().list)).has(id);
}

export function visibleRows() {
  const { list, forced, context, riding } = flatList();
  const nest = nests();
  const mine = parentsOfMine(list);
  const frames = new Set(list.filter(isFrame).map((task) => task.id));
  const rows = buildRows(list, {
    nest,
    expanded: (id) => forced.has(id) || parentOpen(id, mine),
    // "Add subtask" rows on a board's Open tab only (My tasks adds a piece from the drawer).
    addRows: nest && !isPersonal(store.board) && store.tab === 'open' && !store.phone,
    context: (id) => context.has(id) || frames.has(id),
    adding: (id) => store.adding === id,
  });
  // A frame row kept for a piece that folds away folds with it (TT-36).
  for (const row of rows) {
    const entry = row.kind === 'task' ? riding.get(row.id) : null;
    if (entry) row.folding = entry.phase === 'folding';
  }
  return rows;
}

// What the context line's filtered part counts (TT-33, F5; views.js
// `countShown`): the matching rows of the tab's kind, never a parent kept
// only as context, never a Done piece under its open parent.
export function shownCount() {
  const { list, context } = flatList();
  return countShown(list, { context, tab: store.tab });
}

// TT-69 (F9): the same, split into the top-level rows and the pieces ({ top, pieces }),
// for a person's part of the context line.
export function shownSplit() {
  const { list, context } = flatList();
  return countShownSplit(list, { context, tab: store.tab });
}

export function visibleTasks() {
  return rowTasks(visibleRows());
}

export { flatIndex, frameOf, listParams, parentOpen, rememberLabels, rememberPeople, staysListed, taskFields, viewKey };
