// Drag and drop of the table's rows (TT-26 part B). The grip at the left of a
// row starts it on mousedown; the pointer then moves a drop line between the
// rows (store.drag, drawn by app.css on the row it points at), the mouse-up
// sends ONE `PATCH {after}` through store.moveTask (optimistic, reverted on
// error), Escape cancels. Pointer events instead of the HTML5 drag API: no
// native ghost image, no dataTransfer quirks, the same steps in every browser
// and in Playwright. Touch has no table (the phone shows the list).
// Near the top or bottom of the window the page scrolls on its own while the
// pointer stays there (a frame loop), and a wheel scroll during a drag moves
// the drop line to the row now under the pointer (review of TT-26B, S4).
import { dropAfter } from './order.js';
import { moveTask, reorderableIds, store, visibleRows } from './store.js';
import { dropTarget } from './tree.js';

const START_PX = 4; // structural: how far the pointer travels before a press becomes a drag
const EDGE_PX = 48; // structural: the band at the top and bottom of the window that scrolls the page
const SCROLL_PX = 8; // structural: how far the page scrolls per frame while the pointer sits in that band

let drag = null; // { id, x, y, moved }
let pointer = { x: 0, y: 0 };
let scrollFrame = null;

export function beginDrag(event, id) {
  if (event.button !== 0 || drag) return;
  event.preventDefault(); // no text selection, no native drag of the title link
  drag = { id, x: event.clientX, y: event.clientY, moved: false };
  pointer = { x: event.clientX, y: event.clientY };
  document.addEventListener('mousemove', onMove);
  document.addEventListener('mouseup', onUp);
  document.addEventListener('keydown', onKey, true);
  window.addEventListener('scroll', onScroll, { passive: true });
}

function finish() {
  document.removeEventListener('mousemove', onMove);
  document.removeEventListener('mouseup', onUp);
  document.removeEventListener('keydown', onKey, true);
  window.removeEventListener('scroll', onScroll);
  if (scrollFrame !== null) window.cancelAnimationFrame(scrollFrame);
  scrollFrame = null;
  drag = null;
  store.drag = null;
}

// The row under the pointer (a task row, a nested "Add subtask" row or a
// context row: every row of the table body carries `data-key`, TT-17), or,
// above the first row / below the last one (the create row, the table's
// bottom edge), the nearest end row.
function target(x, y) {
  const table = document.querySelector('.tt-table');
  const rows = table ? [...table.querySelectorAll('tbody.tt-rows tr[data-key]')] : [];
  if (!rows.length) return null;
  const hit = document.elementFromPoint(x, y);
  const row = hit && hit.closest('tbody.tt-rows tr[data-key]');
  if (row) {
    const box = row.getBoundingClientRect();
    return { key: row.dataset.key, before: y < box.top + box.height / 2 };
  }
  const box = table.getBoundingClientRect();
  if (x < box.left || x > box.right) return null;
  const first = rows[0].getBoundingClientRect();
  if (y < first.top) return { key: rows[0].dataset.key, before: true };
  const last = rows[rows.length - 1];
  if (y > last.getBoundingClientRect().bottom) return { key: last.dataset.key, before: false };
  return null;
}

// What a drop at the pointer's place would do: the `after` for the PATCH
// (undefined = nothing) and the row edge that draws the line (tree.js maps
// the row under the pointer to the dragged row's own level: a subtask moves
// among its siblings, a parent carries its block).
function landing(at) {
  const drop = dropTarget(visibleRows(), drag.id, at.key, at.before);
  if (!drop) return null;
  const after = dropAfter(reorderableIds(drag.id), drag.id, drop.over, drop.before);
  return { ...drop, after };
}

// Where the drop line goes for the pointer's current place.
function aim() {
  if (!drag || !drag.moved) return;
  const at = target(pointer.x, pointer.y);
  const drop = at ? landing(at) : null;
  if (drop) {
    const valid = drop.after !== undefined;
    store.drag = { id: drag.id, over: drop.over, before: drop.before, valid, mark: valid ? drop.mark : null };
  } else if (!store.drag || at) {
    store.drag = { id: drag.id, over: null, before: false, valid: false, mark: null };
  }
}

// The scroll the pointer asks for while it sits in the top or bottom band: -1, 0 or 1.
function edge() {
  if (pointer.y < EDGE_PX) return -1;
  if (pointer.y > window.innerHeight - EDGE_PX) return 1;
  return 0;
}

function autoScroll() {
  scrollFrame = null;
  if (!drag || !drag.moved) return;
  const direction = edge();
  if (!direction) return;
  const before = window.scrollY;
  window.scrollBy(0, direction * SCROLL_PX);
  if (window.scrollY !== before) aim(); // the page moved under the pointer: the line follows
  scrollFrame = window.requestAnimationFrame(autoScroll);
}

function onMove(event) {
  if (!drag) return;
  pointer = { x: event.clientX, y: event.clientY };
  if (!drag.moved) {
    if (Math.abs(event.clientX - drag.x) < START_PX && Math.abs(event.clientY - drag.y) < START_PX) return;
    drag.moved = true;
    store.menu = null;
  }
  event.preventDefault();
  aim();
  if (edge() && scrollFrame === null) scrollFrame = window.requestAnimationFrame(autoScroll);
}

function onScroll() {
  aim();
}

function onUp() {
  if (!drag) return;
  const { id, moved } = drag;
  const at = store.drag;
  const ids = at && at.valid ? reorderableIds(id) : [];
  finish();
  if (!moved || !at || !at.valid) return;
  const after = dropAfter(ids, id, at.over, at.before);
  if (after !== undefined) moveTask(id, after);
}

function onKey(event) {
  if (event.key !== 'Escape' || !drag) return;
  event.stopPropagation(); // the drawer and the menus stay: this Escape only drops the row
  event.preventDefault();
  finish();
}

// True while a row is being carried (the frame shows the grabbing cursor).
export function dragging() {
  return Boolean(store.drag);
}
