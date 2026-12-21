// TT-38b: the Statuses window (the owner's answer to fork 2, 2026-09-26: "yes, in the status
// list: New"): its state, the three writes and the words of a refusal. The last line of
// every status menu, "New status", opens it (components/pickers.js); the window is
// components/statuses.js. Anyone adds a status there (`POST /api/statuses {name, color}`:
// the site offers no "closes the task" switch, that kind stays an agent's tool); an admin
// also renames (`PATCH {name}`) and deletes (`DELETE ?into=`: the window asks where the
// tasks go) a status of the team's own. The order and the colour change through the CLI.
// The page does not check the name itself: the server's refusal is shown under the field
// in the person's language (one rule, the server's; statuses.js `refusalKey`). After each
// write the list is read again (and, when tasks changed with it, the view and the open task).
import { api, ApiError, query } from '../api.js';
import { refusalKey } from '../statuses.js';
import { beginWrite, loadStatuses, refreshAll } from './poll.js';
import { store, t } from './state.js';
import { apiMessage, handleError } from './toasts.js';

let dialogSeq = 0;
// What opened the window (the status control whose menu held "New status"): the focus goes back there.
let opener = null;

export function openStatusesDialog(trigger = null) {
  if (!store.me || store.statusesDialog) return;
  opener = trigger && trigger.focus ? trigger : null;
  store.menu = null;
  dialogSeq += 1;
  store.statusesDialog = { seq: dialogSeq };
  loadStatuses().catch(() => {}); // the counts as they are now
}

// Closed by Close, Escape or a click beside it; the focus goes back to what opened it.
export function closeStatusesDialog({ focus = true } = {}) {
  const open = store.statusesDialog;
  const back = opener;
  store.statusesDialog = null;
  opener = null;
  if (!focus || !open || !back) return;
  window.setTimeout(() => {
    if (back.isConnected) back.focus({ preventScroll: true });
  }, 0);
}

// What the window says under the field when a write did not go through.
export function statusError(err) {
  if (err instanceof ApiError) {
    if (err.code === 'network') return t('error.network');
    const key = refusalKey(err.code);
    if (key) return t(key);
  }
  return t('error.save', { message: apiMessage(err) });
}

// One write of the window: { ok: true, data } or { ok: false, error, code } (error '' when
// the session is gone: the login card shows).
async function write(method, path, body) {
  beginWrite(); // a poll answer asked for before the write is dropped
  try {
    return { ok: true, data: await api(method, path, body) };
  } catch (err) {
    if (err instanceof ApiError && err.status === 401) {
      handleError(err, 'error.save');
      return { ok: false, error: '', code: 'unauthorized' };
    }
    return { ok: false, error: statusError(err), code: err instanceof ApiError ? err.code : 'error' };
  } finally {
    store.pending -= 1;
  }
}

// Add (anyone): the name as typed (the server trims it) and a hue of the palette. A name
// already in the list, with this colour or another, is refused under the field (the
// server's 200 `created: false` or 409 `status_exists`). Resolves { ok, status } or
// { ok: false, error }.
export async function addStatus(name, color) {
  const result = await write('POST', '/api/statuses', { name: String(name ?? ''), color });
  if (!result.ok) return result;
  const { status, created } = result.data || {};
  if (created === false) return { ok: false, error: t('statuses.exists'), code: 'status_exists' };
  await loadStatuses().catch(() => {});
  store.announce = t('statuses.added', { name: status.name });
  return { ok: true, status };
}

// Rename (admin): the tasks move with the name on the server; the view and the open task
// are read again so every cell shows it. The same name again closes the field with no request.
export async function renameStatus(status, name) {
  const value = String(name ?? '');
  if (value.trim() === status.name) return { ok: true, status };
  const result = await write('PATCH', `/api/statuses/${status.id}`, { name: value });
  if (!result.ok) return result;
  await Promise.all([loadStatuses().catch(() => {}), refreshAll({ taskId: store.selectedId })]);
  const renamed = (result.data && result.data.status) || status;
  store.announce = t('statuses.renamed', { name: renamed.name });
  return { ok: true, status: renamed };
}

// Delete (admin): `into` (a status id) takes the tasks that hold it. A 409 `status_in_use`
// (tasks came to it meanwhile) reads the list again, so the window asks where they go.
export async function deleteStatus(status, into = null) {
  const result = await write('DELETE', `/api/statuses/${status.id}${query({ into })}`);
  if (!result.ok) {
    if (result.code === 'status_in_use' || result.code === 'not_found') await loadStatuses().catch(() => {});
    return result;
  }
  await Promise.all([loadStatuses().catch(() => {}), refreshAll({ taskId: store.selectedId })]);
  store.announce = t('statuses.deleted', { name: status.name });
  return { ok: true, moved: (result.data && result.data.moved) || 0 };
}
