// TT-104: the admin's Boards window (the gear's "Boards" row) and the empty page's first
// board: the window's state and the writes. Create `POST /api/boards {name}`, rename and
// move and the load flag `PATCH /api/boards/{slug}` (`name`, `after`, `load`), delete
// `DELETE /api/boards/{slug}` (refused while tasks are on it: the count comes back). The
// server's refusal is shown in the person's language (boards.js `boardRefusalKey`). After
// each write the boards are read again; a board the page stood on that went leaves it on My
// tasks.
import { api, ApiError } from '../api.js';
import { boardRefusalKey } from '../boards.js';
import { translatePlural } from '../i18n.js';
import { beginWrite, loadBoards, refreshAll } from './poll.js';
import { MINE, store, t } from './state.js';
import { apiMessage, handleError } from './toasts.js';
import { selectBoard } from './view.js';

let dialogSeq = 0;
let opener = null;

export function openBoardsDialog(trigger = null) {
  if (!store.me || store.me.role !== 'admin' || store.boardsDialog) return;
  opener = trigger && trigger.focus ? trigger : null;
  store.menu = null;
  dialogSeq += 1;
  store.boardsDialog = { seq: dialogSeq };
  loadBoards().catch(() => {});
}

export function closeBoardsDialog({ focus = true } = {}) {
  const open = store.boardsDialog;
  const back = opener;
  store.boardsDialog = null;
  opener = null;
  if (!focus || !open) return;
  window.setTimeout(() => {
    const target = back && back.isConnected ? back : document.querySelector('.tt-gear');
    if (target) target.focus({ preventScroll: true });
  }, 0);
}

// What the window says when a write did not go through.
export function boardError(err) {
  if (err instanceof ApiError) {
    if (err.code === 'network') return t('error.network');
    if (err.code === 'board_in_use' && Number.isInteger(err.tasks)) return translatePlural(store.lang, 'boards.inUse', err.tasks);
    const key = boardRefusalKey(err.code, err.message);
    if (key) return t(key);
  }
  return t('error.save', { message: apiMessage(err) });
}

async function write(method, path, body) {
  beginWrite();
  try {
    return { ok: true, data: await api(method, path, body) };
  } catch (err) {
    if (err instanceof ApiError && err.status === 401) {
      handleError(err, 'error.save');
      return { ok: false, error: '', code: 'unauthorized' };
    }
    return { ok: false, error: boardError(err), code: err instanceof ApiError ? err.code : 'error' };
  } finally {
    store.pending -= 1;
  }
}

// Create (the window's add row and the empty page's first board): { ok, board } or { ok: false, error }.
export async function addBoard(name) {
  const result = await write('POST', '/api/boards', { name: String(name ?? '') });
  if (!result.ok) return result;
  await loadBoards().catch(() => {});
  store.announce = t('boards.added', { name: result.data.name });
  return { ok: true, board: result.data };
}

// The empty page's first board: created, then the page opens it.
export async function addFirstBoard(name) {
  const result = await addBoard(name);
  if (result.ok) selectBoard(result.board.slug);
  return result;
}

async function change(board, body, announce) {
  const result = await write('PATCH', `/api/boards/${encodeURIComponent(board.slug)}`, body);
  if (!result.ok) {
    if (result.code === 'not_found') await loadBoards().catch(() => {});
    return result;
  }
  await loadBoards().catch(() => {});
  const now = (result.data && result.data.board) || board;
  if (announce) store.announce = t(announce, { name: now.name });
  return { ok: true, board: now };
}

// Rename: the slug stays (links, agents). The same name again closes the field with no request.
export async function renameBoard(board, name) {
  const value = String(name ?? '');
  if (value.trim() === board.name) return { ok: true, board };
  return change(board, { name: value }, 'boards.renamed');
}

// A move one place up or down: `after` the board it lands behind (null: the top).
export function moveBoard(board, after) {
  return change(board, { after }, 'boards.moved');
}

// The load flag: the view is read again, so the load row comes or goes on the board shown.
export async function setBoardLoad(board, on) {
  const result = await change(board, { load: Boolean(on) }, on ? 'boards.loadOn' : 'boards.loadOff');
  if (result.ok && store.board === board.slug) refreshAll().catch(() => {});
  return result;
}

export async function deleteBoard(board) {
  const result = await write('DELETE', `/api/boards/${encodeURIComponent(board.slug)}`);
  if (!result.ok) {
    if (result.code === 'not_found' || result.code === 'board_in_use') await loadBoards().catch(() => {}); // the counts as they are
    return result;
  }
  await loadBoards().catch(() => {});
  if (store.board === board.slug) selectBoard(MINE);
  else refreshAll().catch(() => {});
  store.announce = t('boards.deleted', { name: board.name });
  return { ok: true };
}
