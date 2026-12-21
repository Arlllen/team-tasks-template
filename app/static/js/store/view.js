// The address and the history, the view switch, the expanded parents, the header
// sort and the manual order (TT-48: part of store.js).
import { api, ApiError } from '../api.js';
import { moveAfter, nextSort, sortFromText, sortToText, stepAfter } from '../order.js';
import { isClosed } from '../statuses.js';
import { expandedFromText, expandedToText, levelIds } from '../tree.js';
import { isPersonal, MINE, popFocus, pushedState, readPlace, replacedState, viewSearch } from '../views.js';
import { clearCelebrations } from './celebrate.js';
import { closeTask, openTask } from './drawer.js';
import { loadCols } from './layout.js';
import { beginWrite, loadTasks, refreshAll } from './poll.js';
import { activeSort, parentOpen, visibleRows } from './rows.js';
import { LS_BOARD, LS_COLLAPSED, LS_EXPANDED, LS_SORT, lsGet, lsSet, store, t } from './state.js';
import { handleError } from './toasts.js';
import { forgetRecent } from './writes.js';

// ---------------------------------------------------------------- URL, view

// The address follows the page's place (views.js `viewSearch`: the view, the
// tab while it is Done, the open task). TT-33 (UX round 2, F1): opening a
// task and a board switch PUSH a history entry (`push`), so Back undoes them;
// TT-69 (UX round 3, F3): so does the Open / Done tab; everything else (the
// filters, the search, the sort) replaces the current entry, keeping its mark
// (views.js `replacedState`). Back and Forward come back through `onPopState`.
function placeUrl(task = store.selectedId) {
  return `${window.location.pathname}${viewSearch({ board: store.board, tab: store.tab, task })}`;
}

function syncUrl({ push = false } = {}) {
  // A close's own Back is still on its way (a click outside the drawer that
  // lands on another task or a board pill): the address is written once it
  // has landed, as a push if any change on the way asked for one.
  if (backPending) {
    backPending.sync = push || backPending.sync === 'push' ? 'push' : 'replace';
    return;
  }
  const url = placeUrl();
  const current = window.history.state;
  const task = store.selectedId !== null;
  if (push) window.history.pushState(pushedState(current, { task }), '', url);
  else window.history.replaceState(replacedState(current, { task }), '', url);
}

// The Back a close sends (`history.go(-n)`) lands a moment later, as a
// popstate of its own; until then the page writes no address (above).
let backPending = null; // { sync: null | 'replace' | 'push' }
const BACK_WAIT_MS = 1000;

function goBack(steps) {
  const pending = { sync: null };
  backPending = pending;
  window.history.go(-steps);
  // A traversal that never lands (it always should) must not swallow the addresses after it.
  window.setTimeout(() => {
    if (backPending === pending) settleBack();
  }, BACK_WAIT_MS);
}

function settleBack() {
  const { sync } = backPending;
  backPending = null;
  if (sync) syncUrl({ push: sync === 'push' });
}

// Back or Forward landed on an entry: the page goes where its address says
// (the view and the tab, the drawer open on its task or closed), writing no
// history of its own. The focus (views.js `popFocus`) returns to the row a
// closed drawer came from; TT-69 (F3: after Back the focus sat on BODY or on
// the previous view's tab, and the next Tab started mid-page): a landing that
// changed the view puts it on the view's selected tab once the list is on the
// screen. The page's own close already showed the list: its landing only
// writes the address of whatever was opened meanwhile.
function onPopState() {
  if (backPending) {
    settleBack();
    return;
  }
  if (store.auth !== 'in') return;
  const place = readPlace(new URLSearchParams(window.location.search), { boards: store.boards.map((board) => board.slug) });
  const viewChanged = place.board !== store.board || place.tab !== store.tab;
  const was = document.activeElement;
  const focus = popFocus({ viewChanged, task: place.task, drawerWasOpen: store.selectedId !== null });
  const landed = viewChanged ? showView(place.board, place.tab, { url: false }) : null;
  if (place.task === null) closeTask({ url: false });
  else openTask(place.task, { url: false, keepOpener: store.selectedId !== null });
  if (focus === 'tab') Promise.resolve(landed).then(() => focusSelectedTab(was));
}

// The view's selected tab takes the focus (TT-69, F3), unless the person put it
// somewhere else while the list loaded: only a focus still on BODY, on a node
// that left the page, or on the element that had it when Back was pressed moves.
function focusSelectedTab(was) {
  window.Vue.nextTick(() => {
    const active = document.activeElement;
    if (active && active !== document.body && active.isConnected && active !== was) return;
    const tab = document.querySelector('.tt-tab[data-selected]');
    if (tab) tab.focus({ preventScroll: true });
  });
}

async function loadParentDetail(parentId) {
  if (store.parentDetail && store.parentDetail.id === parentId) return;
  try {
    const parent = await api('GET', `/api/tasks/${parentId}`);
    if (store.detail && store.detail.parent_id === parentId) store.parentDetail = parent;
  } catch {
    /* the breadcrumb still carries the parent's title; only the requester fallback is missing */
  }
}

// The title of a parent as this view knows it (a list row, or the open task).
function parentTitle(parentId) {
  const known = store.tasks.find((task) => task.id === parentId) || (store.detail && store.detail.id === parentId ? store.detail : null);
  return known ? known.title : '';
}

function resetView() {
  clearCelebrations();
  store.menu = null;
  store.drag = null;
  store.tasks = [];
  store.recent = [];
  store.listReady = false;
  store.viewKey = '';
  // Done tasks live only in the Done tab: the status filter is Open-only (TT-38b: no status
  // that closes a task is a choice there).
  if (store.tab === 'done' || isClosed(store.filters.status)) store.filters.status = '';
  prefillMine();
}

// In My tasks a new task is mine unless I pick other people; leaving the view
// takes that automatic "me" away again.
function prefillMine() {
  const draft = store.newTask;
  if (store.board === MINE && store.me && !draft.assignees.length) {
    draft.assignees = [store.me.id];
    draft.autoMine = true;
  } else if (store.board !== MINE && draft.autoMine) {
    draft.assignees = [];
    draft.autoMine = false;
  }
}

// A board switch (a pill, the phone's select) is a history step (TT-33, F1);
// TT-69 (UX round 3, F3: Back from Done skipped the board and on the phone left
// the site) so is the Open / Done tab.
export function selectBoard(slug) {
  if (store.board === slug && store.listReady) return;
  showView(slug, store.tab, { push: true });
}

export function selectTab(tab) {
  if (store.tab === tab && store.listReady) return;
  showView(store.board, tab, { push: true });
}

// Switch the view (board and tab) and load it. `url: false`: the address is
// already there (Back / Forward). Resolves once the view's list is loaded.
function showView(board, tab, { push = false, url = true } = {}) {
  // TT-36: a header sort on My tasks is a lens: it holds across its two tabs
  // and is gone on the next entry into My tasks (a board keeps its own).
  const entering = board !== store.board || board !== MINE;
  store.board = board;
  store.tab = tab;
  lsSet(LS_BOARD, board);
  closeTask({ url: false, focus: false });
  resetView();
  if (entering) loadSort();
  loadCols();
  loadExpanded();
  if (url) syncUrl({ push });
  return loadTasks();
}

// ---------------------------------------------------------------- expanded parents (TT-17)

function expandedKey(prefix = LS_EXPANDED) {
  return `${prefix}.${store.me ? store.me.id : 0}.${store.board}`;
}

// Which parents this person left open on this board the last time, from this
// browser. TT-36: My tasks nests too (its Open tab), and there a parent with a
// piece of mine opens by itself, so the ones closed by hand are kept as well;
// I asked never nests and stores nothing.
function stores() {
  return !isPersonal(store.board) || store.board === MINE;
}

function idsOf(ids) {
  const out = {};
  for (const id of ids) out[id] = true;
  return out;
}

function loadExpanded() {
  store.expanded = stores() ? idsOf(expandedFromText(lsGet(expandedKey()))) : {};
  store.collapsed = store.board === MINE ? idsOf(expandedFromText(lsGet(expandedKey(LS_COLLAPSED)))) : {};
}

function saveExpanded() {
  if (!stores()) return;
  const text = (map) => {
    const ids = Object.keys(map).filter((id) => map[id]).map(Number);
    return ids.length ? expandedToText(ids) : null;
  };
  lsSet(expandedKey(), text(store.expanded));
  if (store.board === MINE) lsSet(expandedKey(LS_COLLAPSED), text(store.collapsed));
}

export function isExpanded(id) {
  return parentOpen(id);
}

export function setExpanded(id, open) {
  if (parentOpen(id) === Boolean(open)) return;
  if (open) {
    store.expanded[id] = true;
    delete store.collapsed[id];
  } else {
    delete store.expanded[id];
    if (store.board === MINE) store.collapsed[id] = true;
  }
  store.menu = null;
  saveExpanded();
}

export function toggleExpanded(id) {
  setExpanded(id, !parentOpen(id));
}

// The "Add subtask" row's draft under a parent, made on first use. TT-72: its
// people are the pre-fill until `picked` (store/writes.js `piecePeople`).
export function subDraft(parentId) {
  if (!store.subDrafts[parentId]) store.subDrafts[parentId] = { title: '', assignees: [], deadline: '', label: '', picked: false };
  return store.subDrafts[parentId];
}

// ---------------------------------------------------------------- the header sort (TT-26)

function sortKey() {
  return `${LS_SORT}.${store.me ? store.me.id : 0}.${store.board}`;
}

// What a view is sorted by before anyone touched its headers: a header sort,
// or null for the view's own order (a board: its manual order; My tasks: the
// order of urgency on its Open tab, order.js `urgencyOrder`, TT-36, the owner's
// 17:20 ruling on the UX round 1 fork; its Done tab: the most recently done
// first). The third click on a header returns THIS default, and a board's
// choice is stored explicitly (`none` = the manual order) so a default can be
// turned off as well as on.
export const DEFAULT_SORT = { [MINE]: null };
const SORT_NONE = 'none';

function defaultSort() {
  const sort = DEFAULT_SORT[store.board];
  return sort ? { ...sort } : null;
}

// Whether the view remembers its header sort. TT-36 (owner + orchestrator,
// ~17:35): on My tasks a header sort is a lens, not a setting: never stored,
// so every entry into My tasks (a reload, the next visit, a board and back)
// starts in the order of urgency; the boards keep remembering theirs (TT-26B).
function remembersSort() {
  return store.board !== MINE; // review S2: the hidden I asked view keeps remembering, as TT-26B made it
}

// The sort this person chose for this view the last time, from this browser;
// the view's default when nothing was chosen yet (always, on My tasks).
function loadSort() {
  const stored = remembersSort() ? lsGet(sortKey()) : null;
  store.sort = stored === null ? defaultSort() : sortFromText(stored);
}

function saveSort() {
  if (remembersSort()) lsSet(sortKey(), sortToText(store.sort) || SORT_NONE);
}

// A click on a column header: ascending, then descending, then the view's
// default (its own order) again; another column starts ascending. The choice
// is remembered here (a board), never sent to the server (docs/API.md: a
// client sorts on its side).
export function cycleSort(key) {
  store.sort = nextSort(store.sort, key) || defaultSort();
  store.drag = null;
  saveSort();
}

// The sort note's "Back to board order" / "Back to urgency" (TT-33, F10; TT-36):
// what the third header click does.
export function resetSort() {
  store.sort = defaultSort();
  store.drag = null;
  saveSort();
}

// ---------------------------------------------------------------- the manual order (TT-26)

// Rows can be dragged and moved with the keyboard on a board's Open tab in
// its own order: not on My tasks (the order is per board), not on the Done
// tab (listed by closing time), not under a header sort, not on the phone.
export function canReorder() {
  return store.auth === 'in' && !store.phone && !isPersonal(store.board) && store.tab === 'open' && !activeSort();
}

// The ids of the rows a move of task `id` is judged against (TT-17: its level
// on the screen: the top-level rows, or its siblings under their parent).
export function reorderableIds(id) {
  return levelIds(visibleRows(), id);
}

// One `PATCH {after}` (null = to the top), optimistic: the list takes the new
// order at once and goes back if the server refuses; then the view re-fetches
// (the server renumbers positions as it likes). A moved task is no longer
// "recent": it stays where it was dropped, not at the bottom.
export async function moveTask(id, after) {
  const before = store.tasks;
  store.tasks = moveAfter(store.tasks, id, after);
  forgetRecent(id);
  beginWrite();
  try {
    await api('PATCH', `/api/tasks/${id}`, { after });
  } catch (err) {
    store.tasks = before;
    if (err instanceof ApiError && err.status === 404) forgetRecent(id);
    handleError(err, 'error.save');
  } finally {
    store.pending -= 1;
  }
  await refreshAll();
}

// Alt+ArrowUp / Alt+ArrowDown on a focused row: one row up or down among the
// rows on screen, said aloud for a screen reader ("Moved below X", "Moved to
// the top"). False when the row is already at that end.
export function moveByKey(id, direction) {
  if (!canReorder()) return false;
  const after = stepAfter(reorderableIds(id), id, direction);
  if (after === undefined) return false;
  const under = after === null ? null : store.tasks.find((task) => task.id === after);
  store.announce = ''; // the same sentence twice must still be announced
  window.setTimeout(() => {
    store.announce = under ? t('order.movedBelow', { title: under.title }) : t('order.movedTop');
  }, 0);
  moveTask(id, after);
  return true;
}

export { backPending, goBack, loadExpanded, loadParentDetail, loadSort, onPopState, parentTitle, placeUrl, prefillMine, resetView, syncUrl };
