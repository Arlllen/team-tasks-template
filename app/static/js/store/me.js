// TT-52: the name the team sees, changed by the person themselves: the "Your name" dialog's
// state (opened from the bar's name or from the gear's Name item), the save (`PATCH
// /api/me {name}`, the server's rule: docs/API.md, Me), and the refresh that puts the new
// name everywhere on the page without a reload: the people list and the labels (the
// namesake rule), the list's tasks (Assignees, Author, their discs' initials), the open
// task (its people, comments, history), a subtask's parent, the load row (read with the
// list). The page does not check the rule itself: the server's 400 `bad_name` is shown under
// the field in the person's language (one rule, one place).
import { api, ApiError } from '../api.js';
import { beginWrite, loadUsers, refreshAll } from './poll.js';
import { store, t } from './state.js';
import { apiMessage, handleError } from './toasts.js';

let dialogSeq = 0;

// `from`: 'bar' (the name in the bar) or 'gear' (the gear's Name item), where the focus goes back.
export function openNameDialog(from = 'bar') {
  if (!store.me || store.nameDialog) return; // open already: what was typed stays
  store.menu = null;
  dialogSeq += 1;
  store.nameDialog = { from, seq: dialogSeq };
}

// Closed by Cancel, Escape, a click beside it or a save; the focus goes back to what opened it.
export function closeNameDialog({ focus = true } = {}) {
  const dialog = store.nameDialog;
  store.nameDialog = null;
  if (!focus || !dialog) return;
  window.setTimeout(() => {
    const back = document.querySelector(dialog.from === 'gear' ? '.tt-gear' : '.tt-topbar .tt-me');
    if (back) back.focus({ preventScroll: true });
  }, 0);
}

// What the dialog says under the field when the save did not go through.
export function nameError(err) {
  if (err instanceof ApiError && err.code === 'bad_name') return t('name.rule');
  if (err instanceof ApiError && err.code === 'network') return t('error.network');
  return t('error.save', { message: apiMessage(err) });
}

// The dialog's Save (and Enter): the typed text as it is (the server trims it). The same
// name again closes the dialog without a request. Resolves { ok } or { ok: false, error }.
export async function saveName(typed) {
  const me = store.me;
  if (!me) return { ok: false, error: '' };
  const value = String(typed ?? '');
  if (value.trim() === me.name) {
    closeNameDialog();
    return { ok: true };
  }
  beginWrite(); // a poll answer asked for before the rename is dropped (it carries the old name)
  let fresh = null;
  try {
    fresh = await api('PATCH', '/api/me', { name: value });
  } catch (err) {
    if (err instanceof ApiError && err.status === 401) {
      handleError(err, 'error.save'); // signed out: the login card
      return { ok: false, error: '' };
    }
    return { ok: false, error: nameError(err) };
  } finally {
    store.pending -= 1;
  }
  store.me = fresh;
  closeNameDialog();
  store.announce = t('name.saved', { name: fresh.name });
  await Promise.all([loadUsers().catch(() => {}), refreshAll({ taskId: store.selectedId }), refreshParent()]);
  return { ok: true };
}

// The open subtask's parent, read for its requester line (store/view.js loadParentDetail).
async function refreshParent() {
  const parent = store.parentDetail;
  if (!parent) return;
  try {
    const again = await api('GET', `/api/tasks/${parent.id}`);
    if (store.parentDetail && store.parentDetail.id === parent.id) store.parentDetail = again;
  } catch {
    /* the requester line keeps the old name until the drawer opens it again */
  }
}

// ---------------------------------------------------------------- TT-67: the notifications

// The gear's Notifications section: one setting with the bot's /notify_settings (docs/API.md,
// Me, "The notifications"). The tick moves at once (the person's own setting, like the
// language), then `PATCH /api/me {notify_mode}` or `{notify_outlets}`; the answer is the person
// as the server has them now (its `teams` too, so "Where" follows). A refusal (a 400: Teams
// went away meanwhile; the network) puts the tick back and shows the error toast. Only the
// newest pick's answer counts: two quick picks never end on the first one.
// TT-74: the gear's rows move the choice with the arrow keys, a pick per key, so quick picks are
// the rule: the PATCHes go one at a time in the page's order (two on two connections could reach
// the server the other way round and store the older one), and a pick overtaken by a newer one
// of the same setting while it waits is never sent. So a refusal cannot put back the pick before
// it (that one may never have been sent): it puts back what the server last confirmed, the
// newest successful answer's value, else the one the page loaded (the review's MUST-FIX 1).
let notifySeq = 0;
let notifyLine = Promise.resolve();
const notifyWanted = { notify_mode: 0, notify_outlets: 0 }; // the newest pick's number per setting
const NOTIFY_KEYS = ['notify_mode', 'notify_outlets'];
const notifyConfirmed = new WeakMap(); // a loaded person (store.me) -> the settings as the server last confirmed them

export function setNotifyMode(mode) {
  return saveNotify('notify_mode', mode);
}

export function setNotifyOutlets(outlets) {
  return saveNotify('notify_outlets', outlets);
}

function saveNotify(key, value) {
  const me = store.me;
  if (!me || me[key] === value) return Promise.resolve(false);
  // the first pick on this loaded person: what the page loaded is what the server holds (every
  // new load of /api/me is a new object, so it starts over)
  if (!notifyConfirmed.has(me)) notifyConfirmed.set(me, Object.fromEntries(NOTIFY_KEYS.map((k) => [k, me[k]])));
  me[key] = value;
  notifySeq += 1;
  const seq = notifySeq;
  notifyWanted[key] = seq;
  const turn = notifyLine.then(() => sendNotify(me, key, value, seq));
  notifyLine = turn;
  return turn;
}

async function sendNotify(me, key, value, seq) {
  if (notifyWanted[key] !== seq) return true; // a newer pick of this setting is on its way
  try {
    const fresh = await api('PATCH', '/api/me', { [key]: value });
    if (fresh && fresh.id === me.id) {
      const confirmed = notifyConfirmed.get(me);
      for (const k of NOTIFY_KEYS) if (k in fresh) confirmed[k] = fresh[k]; // every answer, the newest pick's or not
    }
    if (seq === notifySeq && store.me === me && fresh && fresh.id === me.id) Object.assign(me, fresh);
    return true;
  } catch (err) {
    // the newest pick of this setting refused: back to what the server last confirmed
    if (notifyWanted[key] === seq && store.me === me && me[key] === value) me[key] = notifyConfirmed.get(me)[key];
    handleError(err, 'error.save');
    return false;
  }
}
