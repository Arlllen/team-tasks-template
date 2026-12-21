// TT-107: the admin's Team page window (the gear's "Team page" row): who owns which board and
// the house rules for agents, the text every agent kit and get_contract carry. Read
// `GET /api/team`, save `PUT /api/team {text, revision}`, back to the team file with `text:
// null`. A save names the revision the window read; another admin's save in between is 409
// `stale`: the window keeps the person's text, takes the page as it is now and says so, so a
// second Save is a deliberate overwrite (the drawer's habit).
import { api, ApiError } from '../api.js';
import { beginWrite } from './poll.js';
import { store, t } from './state.js';
import { apiMessage, handleError } from './toasts.js';

let dialogSeq = 0;
let opener = null;

export function openTeamDialog(trigger = null) {
  if (!store.me || store.me.role !== 'admin' || store.teamDialog) return;
  opener = trigger && trigger.focus ? trigger : null;
  store.menu = null;
  dialogSeq += 1;
  store.teamDialog = { seq: dialogSeq, page: null, error: '' };
  const seq = dialogSeq;
  api('GET', '/api/team')
    .then((data) => {
      if (store.teamDialog && store.teamDialog.seq === seq) store.teamDialog.page = data.team;
    })
    .catch((err) => {
      if (err instanceof ApiError && err.status === 401) return handleError(err, 'error.load');
      if (store.teamDialog && store.teamDialog.seq === seq) store.teamDialog.error = teamError(err);
    });
}

export function closeTeamDialog({ focus = true } = {}) {
  const open = store.teamDialog;
  const back = opener;
  store.teamDialog = null;
  opener = null;
  if (!focus || !open) return;
  window.setTimeout(() => {
    const target = back && back.isConnected ? back : document.querySelector('.tt-gear');
    if (target) target.focus({ preventScroll: true });
  }, 0);
}

// What the window says when a read or a write did not go through.
export function teamError(err) {
  if (err instanceof ApiError) {
    if (err.code === 'network') return t('error.network');
    if (err.code === 'stale') return t('team.stale');
    if (err.code === 'bad_team' && /bytes/.test(err.message)) return t('team.long', { max: store.teamDialog?.page?.max_bytes ?? 4096 });
    if (err.code === 'bad_team' && /empty/.test(err.message)) return t('team.empty');
  }
  return t('error.save', { message: apiMessage(err) });
}

// Save the text (null: back to the team file): { ok } or { ok: false, error }; on `stale` the
// window's revision moves to the page's now, the person's text stays.
export async function saveTeam(text, revision) {
  beginWrite();
  try {
    const data = await api('PUT', '/api/team', { text, revision });
    if (store.teamDialog) store.teamDialog.page = data.team;
    store.announce = t(text === null ? 'team.cleared' : 'team.saved');
    return { ok: true, page: data.team };
  } catch (err) {
    if (err instanceof ApiError && err.status === 401) {
      handleError(err, 'error.save');
      return { ok: false, error: '' };
    }
    if (err instanceof ApiError && err.code === 'stale') {
      const now = await api('GET', '/api/team').catch(() => null);
      if (now && store.teamDialog) store.teamDialog.page = now.team; // the window keeps the person's draft
    }
    return { ok: false, error: teamError(err) };
  } finally {
    store.pending -= 1;
  }
}
