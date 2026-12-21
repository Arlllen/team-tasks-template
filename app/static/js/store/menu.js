// TT-34: the comment bubble's jump, the row menu and its actions (TT-48: part of
// store.js).
import { isPersonal } from '../views.js';
import { openTask } from './drawer.js';
import { store, t } from './state.js';
import { showToast } from './toasts.js';
import { placeUrl, setExpanded } from './view.js';

// ---------------------------------------------------------------- TT-34: the comment bubble, the row menu

// The comment bubble: the drawer opens on the task and, once its comments are
// read, scrolls to them (TaskPanel watches `store.jump`); a drawer already on
// that task just scrolls.
export function openComments(id) {
  store.jump = { id, to: 'comments' };
  openTask(id);
}

// TT-20b: the row's paperclip: the same, at the files (the task's own, else a comment's).
export function openFiles(id) {
  store.jump = { id, to: 'files' };
  openTask(id);
}

// The task's address in the person's current view (the board or My tasks,
// the tab), what "Copy link" puts on the clipboard: `?task=<id>` opens it
// there for whoever follows the link.
export function taskLink(id) {
  return `${window.location.origin}${placeUrl(id)}`;
}

// The row menu (TT-34; rowmenu.js says which items and where): a right click
// opens it at the pointer, the `⋯` and the keys under their control.
// `anchor` is a rect in window px. Each open is a new menu (`seq`), so it is
// placed and focused again when another row's menu replaces it. `back` (TT-63,
// R4): 'more' when the phone block's `⋯` opened it from the keyboard, where the
// focus returns when it closes.
let rowMenuSeq = 0;
export function openRowMenu(id, anchor, { align = 'start', back = null } = {}) {
  store.menu = null;
  rowMenuSeq += 1;
  store.rowMenu = { id, anchor, align, seq: rowMenuSeq, back };
}

// Escape, Tab, a pick that stays on the list: the focus goes back to the row
// (its title; the phone's block, or its `⋯` when that opened it from the keyboard).
export function closeRowMenu({ focus = false } = {}) {
  const menu = store.rowMenu;
  store.rowMenu = null;
  if (focus && menu) focusRow(menu.id, menu.back);
}

// Review S4: Mark done / Reopen from the row menu takes the row out of the
// list (after the Done celebration's fold, or at once on the Done tab), and
// the focus the menu gave back to it would fall to <body>. Once the row has
// left, the focus goes to the next row still listed (the previous one at the
// end of the list), unless something else took it meanwhile.
export function focusAfterLeave(id) {
  const rows = store.phone ? '.tt-block[data-id]' : '.tt-table tbody tr[data-id]';
  const listed = () => [...document.querySelectorAll(rows)].map((el) => Number(el.dataset.id));
  const ids = listed();
  const at = ids.indexOf(id);
  if (at < 0) return;
  const near = [...ids.slice(at + 1), ...ids.slice(0, at).reverse()];
  const started = Date.now();
  const timer = window.setInterval(() => {
    const now = listed();
    if (now.includes(id)) {
      if (Date.now() - started > 6000) window.clearInterval(timer); // it stayed (a board that keeps done rows)
      return;
    }
    window.clearInterval(timer);
    const active = document.activeElement;
    if (active && active !== document.body && active.isConnected) return;
    const next = near.find((other) => now.includes(other));
    if (next !== undefined) focusRow(next);
  }, 100);
}

export function focusRow(id, back = null) {
  window.setTimeout(() => {
    const block = `.tt-block[data-id="${id}"]`;
    const target = store.phone
      ? (back === 'more' && document.querySelector(`${block} .tt-row-more`)) || document.querySelector(block)
      : document.querySelector(`.tt-table tr[data-id="${id}"] .tt-title`);
    if (target) target.focus({ preventScroll: true });
  }, 0);
}

// Copy link: the task's URL in this view on the clipboard, a toast says so;
// a browser that refuses the clipboard gets the URL in the toast instead.
export async function copyTaskLink(id) {
  const url = taskLink(id);
  try {
    await navigator.clipboard.writeText(url);
    showToast({ kind: 'copied', text: t('toast.linkCopied') });
  } catch {
    showToast({ kind: 'error', text: t('error.copy', { url }) });
  }
}

// Create subtask: on a board's table the parent's "Add subtask" row opens under
// it with the focus in its title (shown before the first piece too); on My tasks,
// I asked and the phone (no nested rows there) the drawer opens on the task
// with the focus in its own "Add subtask" field.
export function startSubtask(id) {
  if (store.phone || isPersonal(store.board)) {
    store.jump = { id, to: 'piece' };
    openTask(id);
    return;
  }
  store.adding = id;
  setExpanded(id, true);
  window.Vue.nextTick(() => {
    const input = document.querySelector(`.tt-table tr.tt-sub-tr[data-parent="${id}"] .tt-new-input`);
    if (input) input.focus();
  });
}

// The empty "Add subtask" row the menu opened goes when the focus leaves it.
export function stopAdding(id) {
  if (store.adding === id) store.adding = null;
}
