// Loading: the list of the view, the poll that holds while the list is touched,
// boards and users, the statuses (TT-38b), the open task's details (TT-48: part of store.js).
import { api, ApiError, query } from '../api.js';
import { nameLabels } from '../format.js';
import { isSubtask } from '../tree.js';
import { arrivedIds, holdPoll, keepY, syncAfter } from '../views.js';
import { noticeDone } from './celebrate.js';
import { closeTask } from './drawer.js';
import { refreshLoad } from './load.js';
import { listParams, rememberLabels, rememberPeople, userById, viewKey } from './rows.js';
import { pointerAt, signedOut } from './session.js';
import { SAVED_MS, store } from './state.js';
import { handleError, showError } from './toasts.js';
import { loadParentDetail } from './view.js';
import { forgetRecent } from './writes.js';

// ---------------------------------------------------------------- loading

let listSeq = 0;
// Bumped when a write starts: a poll answer requested before a write may carry
// the state from before it, so it is dropped (the write re-fetches anyway).
let writeSeq = 0;

function beginWrite() {
  writeSeq += 1;
  store.pending += 1;
}

// A read's word on the page's freshness (TT-54, views.js `syncAfter`): inside a
// refresh cycle (refreshAll: the poll, the re-read after a write) it is kept
// for the cycle, which decides once every read of it answered; a read on its
// own decides at once (the open drawer counts as not read by it).
function noteSync(cycle, part, outcome) {
  if (cycle) cycle[part] = outcome;
  else store.sync = syncAfter(store.sync, withDrawer({ [part]: outcome }), Date.now());
}

function withDrawer(cycle) {
  const detail = cycle.detail || (store.selectedId !== null ? 'unread' : null);
  return { list: cycle.list || null, detail };
}

export async function loadTasks({ poll = false, cycle = null } = {}) {
  // TT-57: the load board's load row is read with its list (the view's entry, each
  // poll, the re-read after a write); it holds on its own while its popover is open.
  refreshLoad();
  const key = viewKey();
  const writes = writeSeq;
  listSeq += 1;
  const seq = listSeq;
  let data;
  try {
    data = await api('GET', `/api/tasks${query(listParams())}`);
  } catch (err) {
    if (seq === listSeq && !poll) handleError(err, 'error.load');
    else if (err instanceof ApiError && err.status === 401) signedOut();
    // TT-33 (B4, external review U4): a poll that cannot reach the server leaves the list as it was
    // and says so, quietly, in the context line ("Updated 3 min ago · no connection"); no toast.
    if (poll && err instanceof ApiError && (err.code === 'network' || err.status >= 500)) noteSync(cycle, 'list', 'down');
    return;
  }
  noteSync(cycle, 'list', 'ok');
  if (seq !== listSeq || key !== viewKey()) return;
  if (poll && writes !== writeSeq) return;
  const fresh = data.tasks || [];
  const sameView = store.listReady && store.viewKey === key;
  // TT-33 (F3): a poll's list waits while the person is touching the list; a
  // newer answer (a write's re-fetch, the next poll) replaces what waits.
  held = null;
  if (poll && sameView && pollTouched()) {
    held = { key, fresh };
    watchHeld();
    return;
  }
  await applyList(fresh, { key, seq, poll: poll && sameView });
}

// TT-52: a poll answer carries each person's current name; the page's labels come from
// store.users / store.people, set at sign-in and after the person's OWN rename. When
// someone renames themselves elsewhere, their tasks arrive with the new name while the
// labels beside them stay old (the disc's initials follow the task, the name does not).
// So on a polled apply: a name in the answer that differs from the one we hold refreshes
// the people once (loadUsers rebuilds store.labels); if it is the signed-in person (a
// rename in another tab), re-read /api/me so the bar and the dialog follow too.
async function syncRenamed(tasks) {
  let stalePeople = false;
  let staleMe = false;
  for (const task of tasks) {
    for (const person of [...(task.assignees || []), task.creator]) {
      if (!person || !person.name) continue;
      const known = userById(person.id) || store.people[person.id];
      if (!known || known.name === person.name) continue;
      stalePeople = true;
      if (store.me && person.id === store.me.id && store.me.name !== person.name) staleMe = true;
    }
  }
  if (stalePeople) await loadUsers().catch(() => {});
  if (staleMe) {
    try {
      const me = await api('GET', '/api/me');
      if (me && store.me && me.id === store.me.id) store.me = me;
    } catch {
      /* keep the current me; the next poll tries again */
    }
  }
}

// A list on the screen. A polled one in the same view: the Done ones made
// elsewhere celebrate, the rows that arrived from others flash, and the
// focused element (else the create row) keeps its place in the viewport
// (TT-33, F3: the page scrolls by what the new rows moved it).
async function applyList(fresh, { key, seq = listSeq, poll = false }) {
  if (poll) {
    await noticeDone(store.tasks, fresh);
    if (seq !== listSeq || key !== viewKey()) return;
  }
  const anchor = poll ? yAnchor() : null;
  const arrived = poll ? arrivedIds(store.tasks, fresh, store.me ? store.me.id : null) : [];
  store.tasks = fresh;
  store.viewKey = key;
  store.listReady = true;
  rememberLabels(fresh);
  rememberPeople(fresh);
  if (poll) await syncRenamed(fresh);
  if (arrived.length) flashArrived(arrived);
  if (anchor) {
    await window.Vue.nextTick();
    if (!anchor.el.isConnected) return;
    const delta = keepY(anchor.top, anchor.el.getBoundingClientRect().top);
    if (delta) window.scrollBy(0, delta);
  }
}

// ---------------------------------------------------------------- the poll that holds (TT-33, F3)

let held = null; // { key, fresh }: a polled list waiting for the person to stop touching the list
let heldTimer = null;
const HELD_CHECK_MS = 250;
const TOUCHED = '.tt-table, .tt-list, [data-new-task], .tt-mnew';

function editingList() {
  const el = document.activeElement;
  if (!el || !el.matches || !el.matches('input, textarea, select')) return false;
  return Boolean(el.closest(TOUCHED));
}

function pollTouched() {
  return holdPoll({
    editing: editingList(),
    menu: Boolean(store.menu),
    dragging: Boolean(store.drag),
    sincePointerMs: performance.now() - pointerAt,
  });
}

// The held list goes on the screen at the next moment nothing is touched (a
// blur, a menu closing, the pointer resting): checked four times a second
// while something waits.
function watchHeld() {
  if (heldTimer !== null) return;
  heldTimer = window.setInterval(() => {
    if (!held || held.key !== viewKey()) {
      held = null;
    } else if (!pollTouched() && store.pending === 0) {
      const { key, fresh } = held;
      held = null;
      applyList(fresh, { key, poll: store.listReady && store.viewKey === key });
    }
    if (!held) {
      window.clearInterval(heldTimer);
      heldTimer = null;
    }
  }, HELD_CHECK_MS);
}

// What keeps its viewport y when a list lands: the focused element inside
// the page's list or create row, else the create row while it is on the
// screen, else the first row on the screen (a create row below the fold must
// not drag the rows the person is reading upwards).
function yAnchor() {
  const vh = window.innerHeight;
  const onScreen = (el) => {
    const box = el.getBoundingClientRect();
    return box.bottom > 0 && box.top < vh;
  };
  const active = document.activeElement;
  let el = active && active !== document.body && active.closest && active.closest(TOUCHED) ? active : null;
  if (!el) {
    const create = document.querySelector('[data-new-task]');
    if (create && onScreen(create)) el = create;
  }
  if (!el) el = [...document.querySelectorAll('.tt-table tbody tr[data-key], .tt-list .tt-block[data-key]')].find((row) => row.getBoundingClientRect().top >= 0 && onScreen(row)) || null;
  return el ? { el, top: el.getBoundingClientRect().top } : null;
}

function flashArrived(ids) {
  for (const id of ids) store.arrived[id] = true;
  window.setTimeout(() => {
    for (const id of ids) delete store.arrived[id];
  }, SAVED_MS);
}

// After a write or a poll: the view, the board counts, the open drawer (the
// poll refreshes the drawer too, so a colleague's comment or edit shows up
// while it is open; drafts and edits in progress live outside store.detail).
// TT-54: one cycle, one word on the freshness: "no connection" shows when the
// list or the open task's details could not be read, and clears only when both
// were (noteSync).
async function refreshAll({ poll = false, taskId = null } = {}) {
  const cycle = { list: null, detail: null };
  await Promise.all([
    loadTasks({ poll, cycle }),
    loadBoards().catch(() => {}),
    loadStatuses().catch(() => {}),
    taskId !== null ? refreshDetail(taskId, { poll, cycle }) : null,
  ]);
  store.sync = syncAfter(store.sync, withDrawer(cycle), Date.now());
}

async function loadBoards() {
  const data = await api('GET', '/api/boards');
  store.boards = data.boards || [];
}

// TT-38b: the statuses (the five and the team's own, in order, each with its colour, its
// kind and its count of tasks), read beside the boards: at sign-in, on every poll and after
// every write, and after the Statuses window's own writes; one small GET. An answer without
// the list leaves the one the page holds (statuses.js stands in with the four until one came).
async function loadStatuses() {
  const data = await api('GET', '/api/statuses');
  if (data && Array.isArray(data.statuses)) store.statuses = data.statuses;
}

// TT-14: the server says who has a photo (`has_avatar`); the disc asks for
// /avatars/<id> only then (format.js `avatarSrc`), so nobody without a photo
// costs a request or a 404 in the console. No probing.
function noteAvatars(users) {
  for (const user of users) {
    if (store.avatars[user.id] === 'broken') continue;
    store.avatars[user.id] = user.has_avatar === true;
  }
}

async function loadUsers() {
  const data = await api('GET', '/api/users');
  store.users = data.users || [];
  store.labels = nameLabels([...store.users, ...Object.values(store.people).filter((person) => !store.users.some((user) => user.id === person.id))]);
  noteAvatars(store.users);
}

let detailSeq = 0;

// The open task with its comments and activity. On a poll: an answer that
// raced a write or a newer read is dropped, an unchanged task is left alone
// (no re-render under the reader), and a failed read stays silent.
// TT-54: a failed read (not the 404 that closes the task) marks the task
// (store.detailFailed): its sections still waiting for their part say "Could
// not load. Retry"; a read the person caused (the open, Retry, a write) says
// "Loading..." again meanwhile. Inside a refresh cycle, or on a poll, the read
// counts in the context line's freshness (noteSync).
export async function refreshDetail(id, { poll = false, cycle = null } = {}) {
  if (store.selectedId !== id) return;
  detailSeq += 1;
  const seq = detailSeq;
  const writes = writeSeq;
  const counts = cycle !== null || poll;
  if (!poll && store.detailFailed === id) store.detailFailed = null;
  try {
    const full = await api('GET', `/api/tasks/${id}`);
    if (counts) noteSync(cycle, 'detail', 'ok');
    if (store.selectedId !== id || seq !== detailSeq) return;
    if (store.detailFailed === id) store.detailFailed = null;
    if (poll && (writes !== writeSeq || store.pending > 0)) return;
    if (poll && store.detail && JSON.stringify(store.detail) === JSON.stringify(full)) return;
    store.detail = full;
    // A subtask without a creator of its own (TT-17): its requester line is the
    // parent's creator, read once per parent.
    if (isSubtask(full) && !full.creator) loadParentDetail(full.parent_id);
  } catch (err) {
    if (store.selectedId !== id || seq !== detailSeq) return;
    if (err instanceof ApiError && err.status === 404) {
      forgetRecent(id); // gone: a new task may get its id (SQLite reuses it)
      showError('error.taskNotFound', { id });
      closeTask();
      return;
    }
    if (!(err instanceof ApiError && err.status === 401)) store.detailFailed = id;
    if (counts && err instanceof ApiError && (err.code === 'network' || err.status >= 500)) noteSync(cycle, 'detail', 'down');
    if (poll) {
      if (err instanceof ApiError && err.status === 401) signedOut();
      return;
    }
    handleError(err, 'error.loadTask'); // TT-54 (review S2): one task, not "the tasks"
  }
}

export { beginWrite, loadBoards, loadStatuses, loadUsers, refreshAll, syncRenamed };
