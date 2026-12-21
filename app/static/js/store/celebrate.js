// The Done celebration: the loud flight, the ghost rows, Undo, and the Done made
// elsewhere that the poll notices (TT-48: part of store.js). TT-38b: a status that
// closes the task other than Done (an agent made one so; the site offers no such
// switch) folds the row the same way but quietly: no flight, no check mark, no
// pulse, the toast "<status>: <title>" with Undo (12 s, held by the pointer).
import { api, ApiError } from '../api.js';
import { flightGeometry, flyStyle, pathSparks, pickVariant } from '../fly.js';
import { DONE } from '../format.js';
import { isClosed } from '../statuses.js';
import { goneFamilies, isFrame, isSubtask } from '../tree.js';
import { isPersonal } from '../views.js';
import { cssMs, flatIndex, frameOf, reducedMotion, staysListed, taskFields, viewKey } from './rows.js';
import { forcedFly } from './session.js';
import { RECENT_DONE_MS, store } from './state.js';
import { dismissToast, showToast, withdrawToast } from './toasts.js';
import { parentTitle } from './view.js';
import { forgetRecent, patchTask } from './writes.js';

// ---------------------------------------------------------------- the Done celebration

let celebrationSeq = 0;

function clearEntry(entry) {
  for (const timer of entry.timers || []) window.clearTimeout(timer);
}

export function clearCelebrations() {
  for (const entry of Object.values(store.celebrating)) clearEntry(entry);
  store.celebrating = {};
}

function dropEntry(id, seq) {
  const entry = store.celebrating[id];
  if (entry && entry.seq === seq) {
    clearEntry(entry);
    delete store.celebrating[id];
  }
}

// ---- the loud celebration (TT-25, owner: "so quiet I assumed it was not
// implemented"): the Questera Q mark crosses the whole viewport with its
// gradient trail and brand-coloured sparks, over the table without taking a
// click. TT-26B (owner): the flight from the bottom-left to the top-right
// corner is the primary variant, Asana's 1.5 s crossing with its easing, the
// sparks shed along the way; the level streak and the spin stay as the
// occasional surprise (fly.js weighs them). Only for the person's OWN Done:
// never on Undo, never for a Done made elsewhere. Reduced motion: a big
// check mark that fades, no movement. `?fly=<name|1-3>` forces a variant
// (the smoke and the recordings; nobody else needs it).
const SPARKS = 60;
let flySeq = 0;
let flyTimer = null;

// The launch pad (UX round 1, F8): the y of the finished row on the screen;
// when no row is on the screen (the phone sheet covers the list, or the row is
// scrolled away) the flight leaves from the lower part of the viewport and
// crosses the whole of it.
function flyOriginY(id) {
  const vh = window.innerHeight;
  const row = document.querySelector(`.tt-table tr[data-id="${id}"], .tt-block[data-id="${id}"]`);
  if (row) {
    const box = row.getBoundingClientRect();
    const y = box.top + box.height / 2;
    if (box.height > 0 && y >= 0 && y <= vh) return y;
  }
  return 0.8 * vh;
}

export function launchFly(originY) {
  const still = reducedMotion();
  const variant = forcedFly || pickVariant();
  flySeq += 1;
  const seq = flySeq;
  const geo = flightGeometry(window.innerWidth, window.innerHeight, originY);
  const sparks = still
    ? []
    : pathSparks(SPARKS, geo, { duration: cssMs('--motion-fly', 1500), life: cssMs('--motion-spark', 900) });
  store.fly = { seq, variant, still, sparks, style: still ? {} : flyStyle(geo) };
  window.clearTimeout(flyTimer);
  // The overlay leaves when the crossing and the last spark (up to 1.2 x --motion-spark) are over.
  const life = still ? cssMs('--motion-still', 1200) : cssMs('--motion-fly', 1500) + 1.2 * cssMs('--motion-spark', 900);
  flyTimer = window.setTimeout(() => {
    if (store.fly && store.fly.seq === seq) store.fly = null;
  }, life + 100);
}

// The status just became Done: check mark + pulse now, the row folds away
// after --motion-hold on Open / My tasks, a toast with Undo for own changes,
// and, for an own change, the loud celebration across the viewport.
// Reduced motion: no ghost row, no timers - the switch is instant.
// TT-38b `quiet`: the status closes the task but is not Done (only Done
// celebrates, the owner's ruling): the same hold and fold, with no flight, no
// check mark and no pulse (`quiet` on the entry, the rows read it), and the
// toast names the status ("Cancelled: <title>", kind `closed`) with the same
// Undo for an own change; a colleague's comes without Undo, as their Done does.
export function celebrate(task, prevStatus, { own, index: at, quiet = false }) {
  const snapshot = { ...taskFields(task), status: quiet ? task.status : DONE };
  const found = flatIndex(task.id);
  // A task that is not a row of this list (a piece set Done from its parent's
  // drawer on My tasks, TT-33) flies and toasts, but leaves no ghost row.
  const listed = (at !== undefined && at >= 0) || found >= 0;
  const index = Math.max(0, at !== undefined && at >= 0 ? at : found);
  // TT-36: on My tasks the frame of this piece (its parent I am not on, the
  // others' pieces) stays while the row folds, though the re-fetch after the
  // Done of my last open piece there no longer lists it (rows.js `flatList`).
  const frame = isSubtask(task) ? frameOf(task.parent_id) : [];
  // The toast for a subtask names the parent (UX round 1: "Done: Монтаж v1 (Видео для Telegram Ads)").
  const toast = {
    kind: quiet ? 'closed' : 'done',
    status: quiet ? task.status : DONE,
    title: task.title,
    parent: isSubtask(task) ? task.parent_title || parentTitle(task.parent_id) : null,
    undo: own ? { id: task.id, prev: prevStatus, snapshot, index, view: viewKey(), listed, frame } : null,
  };
  // The flight takes off from the row (reduced motion: the still check), and the
  // toast with Undo comes with the pick (TT-69, UX round 3 F1: it used to wait for
  // the flight's end, 1.5 s, and three of four missed it). The flight's overlay
  // takes no pointer, so Undo is clickable while the Q crosses.
  if (own && !quiet) launchFly(flyOriginY(task.id));
  showToast(toast);
  if (reducedMotion() || !listed) return;
  const existing = store.celebrating[task.id];
  if (existing) clearEntry(existing);
  celebrationSeq += 1;
  const seq = celebrationSeq;
  store.celebrating[task.id] = { seq, phase: 'done', snapshot, index, timers: [], frame, quiet };
  const entry = store.celebrating[task.id];
  const hold = cssMs('--motion-hold', 900);
  const fold = cssMs('--motion-fold', 250);
  entry.timers.push(
    window.setTimeout(() => {
      const current = store.celebrating[task.id];
      if (!current || current.seq !== seq) return;
      if (store.tab === 'done' || staysListed(task)) {
        dropEntry(task.id, seq); // the Done tab keeps the row, and so does an open parent its Done subtask: nothing folds
        return;
      }
      current.phase = 'folding';
      current.timers.push(window.setTimeout(() => dropEntry(task.id, seq), fold));
    }, hold),
  );
}

function cancelCelebration(id) {
  const entry = store.celebrating[id];
  if (entry) dropEntry(id, entry.seq);
  // its own toast only, of the two a stack may show: a live Undo toast of another task stays
  withdrawToast((toast) => (toast.kind === 'done' || toast.kind === 'closed') && (!toast.undo || toast.undo.id === id));
}

// A person taken off a task (TT-33, F12: the phone's x fired at once with no
// way back): the toast "Removed <name>" with Undo, which puts the previous
// list back with one PATCH.
export function toastRemoved(taskId, name, previous) {
  showToast({ kind: 'removed', name, undo: { kind: 'people', id: taskId, ids: previous } });
}

export async function undoRemoved(toast = store.toast) {
  if (!toast || !toast.undo || toast.undo.kind !== 'people') return;
  const { id, ids } = toast.undo;
  dismissToast(toast.id);
  const place = focusRestored(id);
  await patchTask(id, { assignee_ids: [...ids] });
  place();
}

// TT-69 (UX round 3, F4a: after Undo the focus fell to BODY, on the same list and
// from another board): the restored task's status control, where the eye goes to
// see it came back: its row's status cell (the phone card's status button) while
// that row is on the screen, else the drawer's status while the drawer shows that
// task, else the first row's title. Placed once the toast has gone, and again after
// the PATCH's re-read unless the person put the focus somewhere meanwhile (the
// returned function).
function restoredTarget(id) {
  // Drawn (not under the phone sheet's display: none) and inside the window; an unfolding
  // row is still 0 px tall when the toast leaves.
  const onScreen = (el) => {
    if (!el || !el.getClientRects().length) return null;
    const box = el.getBoundingClientRect();
    return box.bottom >= 0 && box.top <= window.innerHeight ? el : null;
  };
  const row = onScreen(document.querySelector(`.tt-table tr[data-id="${id}"] td.tt-cell-status > .tt-fold[tabindex], .tt-list .tt-block[data-id="${id}"] .tt-block-status`));
  if (row) return row;
  const drawer = store.detail && store.detail.id === id ? document.querySelector('.tt-drawer .tt-field-status .tt-status-block, .tt-msheet .tt-field-status .tt-status-block') : null;
  if (drawer) return drawer;
  return document.querySelector('.tt-table tbody tr[data-id] .tt-title, .tt-list .tt-block[data-id] .tt-title');
}

function focusRestored(id) {
  const free = () => {
    const active = document.activeElement;
    return !active || active === document.body || !active.isConnected || Boolean(active.closest && active.closest('.tt-toast-dock'));
  };
  const place = () => {
    window.Vue.nextTick(() => {
      if (!free()) return;
      const target = restoredTarget(id);
      if (target) target.focus({ preventScroll: true });
    });
  };
  place();
  return place;
}

// "Undo" on the Done toast (`toast`: the one pressed, of the two a stack may show): the previous
// status back (one PATCH), the row unfolds.
export async function undoDone(toast = store.toast) {
  if (!toast || !toast.undo) return;
  const { id, prev, snapshot, index, view, listed = true, frame = [] } = toast.undo;
  dismissToast(toast.id);
  const existing = store.celebrating[id];
  if (existing) clearEntry(existing);
  const restored = { ...snapshot, status: prev };
  if (view !== viewKey() || staysListed(snapshot) || !listed) {
    // The person moved to another board or tab since, or the row never left
    // (a Done subtask under its open parent): no ghost row here, the re-fetch
    // after the PATCH decides what this view shows.
    delete store.celebrating[id];
  } else if (!reducedMotion()) {
    celebrationSeq += 1;
    const seq = celebrationSeq;
    store.celebrating[id] = { seq, phase: 'unfolding', snapshot: restored, index, timers: [], frame };
    store.celebrating[id].timers.push(
      window.setTimeout(() => dropEntry(id, seq), cssMs('--motion-fold', 250) + 50),
    );
  } else {
    delete store.celebrating[id];
    if (store.tab !== 'done' && !store.tasks.some((task) => task.id === id)) {
      store.tasks.splice(Math.min(index, store.tasks.length), 0, restored);
    }
  }
  const place = focusRestored(id);
  await patchTask(id, { status: prev });
  place();
}

// The poll found changes made elsewhere (CLI, bot, a colleague): celebrate the
// tasks that turned Done. A row that vanished from Open / My tasks is looked
// up once to tell "done" from "deleted" or "reassigned". On a board a family
// leaves together (a parent turned Done takes its Done subtasks along, a
// deleted one all of them): only the parent is looked up and celebrated,
// however many subtasks went with it (review of TT-17, S1: 14 pieces made
// the notice give up, and each piece cost a request of its own).
// TT-36: the frame rows of My tasks (someone else's part of the plan) are never
// celebrated nor looked up: only my own rows are.
// TT-38b: a colleague's move into another status that closes the task folds
// its row quietly (`quiet`), without Undo. Whether a task is finished is read
// from `closed_at` too (the server sets it exactly while the status closes), so
// a status an agent made a moment ago counts before the page's list has it.
function finished(task) {
  return Boolean(task && (task.closed_at || isClosed(task.status)));
}

async function noticeDone(previous, fresh) {
  const freshIds = new Set(fresh.map((task) => task.id));
  const before = new Map(previous.filter((task) => !isFrame(task)).map((task) => [task.id, task]));
  for (const task of fresh) {
    if (isFrame(task)) continue;
    const old = before.get(task.id);
    if (old && old.status !== DONE && task.status === DONE) {
      celebrate(task, old.status, { own: false });
    } else if (old && !finished(old) && finished(task)) {
      celebrate(task, old.status, { own: false, quiet: true });
    } else if (!old && store.tab === 'done' && task.closed_at) {
      const age = Date.now() - Date.parse(task.closed_at);
      if (age >= 0 && age < RECENT_DONE_MS) celebrate(task, null, { own: false, quiet: task.status !== DONE });
    }
  }
  if (store.tab === 'done') return;
  const { heads, riders } = goneFamilies([...before.values()], freshIds, { nested: !isPersonal(store.board) });
  const gone = heads.filter((task) => !store.celebrating[task.id]);
  if (!gone.length || gone.length > 10) return;
  const lookups = await Promise.all(
    gone.map((task) =>
      api('GET', `/api/tasks/${task.id}`).then(
        (full) => ({ task, full }),
        (err) => {
          if (err instanceof ApiError && err.status === 404) {
            // deleted elsewhere, and the subtasks that left with it
            for (const id of [task.id, ...(riders.get(task.id) || [])]) forgetRecent(id);
          }
          return null;
        },
      ),
    ),
  );
  for (const found of lookups) {
    if (found && found.full.status === DONE && found.task.status !== DONE) {
      celebrate({ ...found.task, ...taskFields(found.full) }, found.task.status, { own: false });
    } else if (found && finished(found.full) && !finished(found.task)) {
      celebrate({ ...found.task, ...taskFields(found.full) }, found.task.status, { own: false, quiet: true });
    }
  }
}

export { cancelCelebration, noticeDone };
