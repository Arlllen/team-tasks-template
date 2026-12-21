// Toasts and the errors they carry (TT-48: part of store.js).
import { ApiError } from '../api.js';
import { hasKey } from '../i18n.js';
import { cssMs } from './rows.js';
import { signedOut } from './session.js';
import { store, t } from './state.js';

// ---------------------------------------------------------------- toasts

// Two at most, nothing waits (TT-69 T7: a new toast took a live Done toast's Undo away):
// `store.toast` is the newest; a toast with Undo that a newcomer found on the screen stays in
// `store.toastUndo`, untouched to the end of its own life, with the newcomer above it. A third
// replaces the newcomer; with no Undo toast on the screen a newcomer replaces the one toast.
// When the newcomer leaves first, the Undo toast is `store.toast` again (the same element).
// Each toast: `id`, and `key` (its element: a toast that replaces another in place keeps the
// key, so the element stays under a pointer that was over it).
let toastSeq = 0;
// The life of each toast on the screen, by id: { ends (ms), pointer (the pointer is over it),
// left (when the pointer and the focus both left it, 0 while they never were on it), timer }.
const lives = new Map();

// When a toast leaves (TT-69, UX round 3 F1: three of four missed the Done toast's Undo):
// never while the pointer is over it or the focus is inside it (`held`: null, its leave
// decides); else at the end of its own life, or `linger` ms after the pointer and the
// focus both left it, whichever is later. Pure (tests/js/tt69.test.mjs).
export function toastLeavesAt({ ends, left = 0, held = false }, linger) {
  if (held) return null;
  return Math.max(ends, left ? left + linger : 0);
}

function onScreen(id) {
  return [store.toast, store.toastUndo].some((toast) => Boolean(toast) && toast.id === id);
}

function hasFocus(id) {
  const el = document.activeElement;
  const toast = el && el.closest ? el.closest('.tt-toast') : null;
  return Boolean(toast && Number(toast.dataset.toast) === id);
}

function arm(id, held) {
  const life = lives.get(id);
  if (!life) return;
  window.clearTimeout(life.timer);
  const at = toastLeavesAt({ ends: life.ends, left: life.left, held }, cssMs('--toast-linger', 2000));
  if (at === null) return;
  life.timer = window.setTimeout(() => {
    if (lives.get(id) !== life) return;
    if (life.pointer || hasFocus(id)) return; // held again meanwhile: its leave arms it again
    leave(id);
  }, Math.max(0, at - Date.now()));
}

// Toast `id` goes; the newcomer going, the Undo toast beside it is the one toast again.
function leave(id) {
  const life = lives.get(id);
  if (life) window.clearTimeout(life.timer);
  lives.delete(id);
  if (store.toastUndo && store.toastUndo.id === id) store.toastUndo = null;
  else if (store.toast && store.toast.id === id) {
    store.toast = store.toastUndo;
    store.toastUndo = null;
  }
}

// A toast lives --toast-life (5 s) from when it appears; the Done toast with
// its Undo --toast-life-done (12 s from the pick, TT-69: it comes with the pick),
// and so does TT-38b's toast of another status that closes the task (`closed`);
// a Done made elsewhere (no Undo) is an ordinary toast.
export function showToast(toast) {
  toastSeq += 1;
  const id = toastSeq;
  const current = store.toast;
  const live = Boolean(current) && lives.has(current.id) && onScreen(current.id);
  let key = id;
  let pointer = false;
  if (live && current.undo && !store.toastUndo) {
    store.toastUndo = current; // stays as it is, its own timer running
  } else if (current) {
    if (live) {
      key = current.key ?? current.id;
      pointer = lives.get(current.id).pointer;
      window.clearTimeout(lives.get(current.id).timer);
    }
    lives.delete(current.id);
  }
  store.toast = { ...toast, id, key };
  const life = (toast.kind === 'done' || toast.kind === 'closed') && toast.undo ? cssMs('--toast-life-done', 12000) : cssMs('--toast-life', 5000);
  lives.set(id, { ends: Date.now() + life, pointer, left: 0, timer: null });
  arm(id, pointer);
}

// A toast's own pointer and focus (app.js, the dock's toasts): `pointerenter` and
// `focusin` hold it; `pointerleave` and `focusout` let it go --toast-linger later
// once neither is on it any more (never before its life ends).
export function holdToast(event, id = store.toast && store.toast.id) {
  const life = lives.get(id);
  if (!life) return;
  if (event && event.type === 'pointerenter') life.pointer = true;
  arm(id, true);
}

export function releaseToast(event, id = store.toast && store.toast.id) {
  const life = lives.get(id);
  if (!life) return;
  if (event && event.type === 'pointerleave') life.pointer = false;
  const next = event && event.type === 'focusout' ? event.relatedTarget : null;
  const inside = next && next.closest ? next.closest('.tt-toast') : null;
  const focus = event && event.type === 'focusout' ? Boolean(inside && Number(inside.dataset.toast) === id) : hasFocus(id);
  const held = life.pointer || focus;
  if (!held) life.left = Date.now();
  arm(id, held);
}

// Undo, Open or a failed write takes a toast away: `id`, else the newest.
export function dismissToast(id = store.toast && store.toast.id) {
  if (id !== null && id !== undefined) leave(id);
}

// A failed write takes its own toast back (celebrate.js), whichever of the two `match` names.
export function withdrawToast(match) {
  for (const toast of [store.toast, store.toastUndo]) if (toast && match(toast)) dismissToast(toast.id);
}

export function showError(key, vars) {
  showToast({ kind: 'error', text: t(key, vars) });
}

function handleError(err, key) {
  if (err instanceof ApiError && err.status === 401) {
    signedOut();
    return;
  }
  if (err instanceof ApiError && err.code === 'network') {
    showError('error.network');
    return;
  }
  showError(key, { message: apiMessage(err) });
}

// The contract's error codes in the reader's language; the server's own
// (English) message only for a code the dictionaries do not know.
function apiMessage(err) {
  const key = err && err.code ? `apiError.${err.code}` : '';
  if (key && hasKey(key)) return t(key);
  return (err && err.message) || String(err);
}

export { apiMessage, handleError };
