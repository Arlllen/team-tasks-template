// Opening and closing the drawer (the phone sheet), the focus it takes and gives
// back, a deep link's row scrolled into view (TT-48: part of store.js).
import { isSubtask, rowKey } from '../tree.js';
import { closeStep } from '../views.js';
import { closeLightbox, releaseTray } from './files.js';
import { updateNarrow } from './layout.js';
import { refreshDetail } from './poll.js';
import { nests } from './rows.js';
import { store } from './state.js';
import { backPending, goBack, placeUrl, setExpanded, syncUrl } from './view.js';

// ---------------------------------------------------------------- the drawer

let phoneScroll = 0;

// `keepOpener`: the task is opened from inside the drawer (a breadcrumb, a
// piece) or from the toast, not from a row of the list, so the row that
// opened the drawer stays the one the focus returns to. Every open is a
// history step (TT-33, F1: Back closes the drawer, or shows the task opened
// before this one); `url: false` when Back / Forward brought the page here.
// `from` (TT-57): a selector of what opened the drawer when it is not a row
// (a load chip's popover), where the focus returns when it closes.
export function openTask(id, { keepOpener = false, url = true, from = null } = {}) {
  if (store.selectedId === id) {
    if (!store.detail) refreshDetail(id); // still loading (a piece opened from the drawer): no second entry
    return;
  }
  // A task opened over the drawer of a deep link opened fresh (the browser's
  // first entry, not the page's): that entry becomes the list's, so closing
  // this one lands on the list, not back on the linked task.
  if (url && !backPending && store.selectedId !== null && !closeStep(window.history.state).back) {
    window.history.replaceState(window.history.state, '', placeUrl(null));
  }
  const known = store.tasks.find((task) => task.id === id);
  // A subtask opens with its parent expanded, so the selected row is on the screen (TT-17;
  // TT-36: My tasks' Open tab nests too).
  if (known && isSubtask(known) && nests()) setExpanded(known.parent_id, true);
  // Every open from the list records its row (TT-28, F15; review MF3: with the
  // table beside the drawer, switching rows is the normal flow, and Escape
  // must return to the row on screen, not to the first one opened).
  if (!keepOpener || store.opener === null) store.opener = { id, phone: store.phone, from };
  if (store.selectedId !== null) releaseTray(store.selectedId); // TT-20b: the previews of the task left go
  closeLightbox({ focus: false });
  store.selectedId = id;
  store.confirmDelete = false;
  store.menu = null;
  store.parentDetail = null;
  store.detail = known ? { ...known, comments: null, events: null, subtasks: null } : null;
  if (store.phone) {
    phoneScroll = window.scrollY;
    window.scrollTo(0, 0);
  }
  updateNarrow();
  if (url) syncUrl({ push: true });
  refreshDetail(id);
}

// Closing the drawer (Escape, the x, a click outside, Back on the phone)
// returns the focus to what opened it (TT-28, UX round 1 F15): the row's
// title link, or the phone block. Only when nothing else took the focus
// meanwhile (a click into the create row keeps its field). A task with no
// row on the screen (TT-33 review S2: a Done task's link opened over Open)
// gives it to the view's selected tab, else its board pill (the phone's board
// select), never to the page's body.
function returnFocus(opener) {
  // A task, not a microtask: a mousedown outside the drawer blurs the page
  // right after its handlers ran, and the focus must come after that.
  window.setTimeout(() => {
    const active = document.activeElement;
    if (active && active !== document.body) return;
    // A parent opened from its context row (TT-17: the muted row above pieces whose parent is not listed) has no data-id.
    let target = opener && opener.from ? document.querySelector(opener.from) : null;
    if (opener && !target) {
      target = opener.phone
        ? document.querySelector(`.tt-block[data-id="${opener.id}"]`)
        : document.querySelector(`.tt-table tr[data-id="${opener.id}"] .tt-title, .tt-table tr.tt-context-row[data-key="${rowKey('c', opener.id)}"] .tt-title`);
    }
    if (!target) target = document.querySelector('.tt-tab[data-selected]') || document.querySelector('.tt-pill[data-selected], .tt-board-select');
    if (target && target.focus) target.focus({ preventScroll: true });
  }, 0);
}

// Closing (the x, Escape, a click outside, the logo): the page goes back over
// the task entries it pushed, to the list the task was opened from (TT-33,
// F1; views.js `closeStep`), or, for a deep link opened fresh, replaces the
// address with the list's, so a close never leaves the site. `oneStep`: the
// phone's "‹ Back", which is the browser's Back (the task opened before this
// one, else the list). `url: false`: close in place, no address change (a
// view switch, a sign-out, Back / Forward already moved it).
export function closeTask({ url = true, focus = true, oneStep = false } = {}) {
  if (store.selectedId === null) return;
  const step = url ? closeStep(window.history.state, { oneStep }) : { back: 0 };
  if (step.back && oneStep) {
    window.history.back(); // onPopState shows what the entry below holds
    return;
  }
  const wasPhone = store.phone;
  const opener = store.opener;
  releaseTray(store.selectedId); // TT-20b: the tray keeps its files, the previews go
  closeLightbox({ focus: false });
  store.selectedId = null;
  store.detail = null;
  store.parentDetail = null;
  store.confirmDelete = false;
  store.menu = null;
  store.opener = null;
  updateNarrow();
  if (step.back) goBack(step.back);
  else if (url) syncUrl();
  if (wasPhone) window.requestAnimationFrame(() => window.scrollTo(0, phoneScroll));
  if (focus) returnFocus(opener);
}

// A deep link's row may sit far down a long board (review of TT-17, S3): once
// the list is on the screen, the selected row is scrolled to the middle of the
// window, a subtask's too (its parent was expanded above). The phone shows the
// sheet over the list, so nothing scrolls there.
function revealSelected() {
  const id = store.selectedId;
  if (id === null || store.phone) return;
  window.Vue.nextTick(() => {
    const row = document.querySelector(`.tt-table tbody tr[data-id="${id}"]`);
    if (row) row.scrollIntoView({ block: 'center' });
  });
}

export { revealSelected };
