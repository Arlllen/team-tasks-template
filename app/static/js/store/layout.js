// The layout: the window's bounds, the fold, the drawer's reflow and width, the
// text size, the table's column widths (TT-48: part of store.js).
import { authorShown, clampWidth, colsKey, colsToText, drawerBounds, drawerKey, drawerWidth, layoutFlags, lengthPx, NARROW_PX, parseCols, parseWidth, readTextStep, reflows, tableMinWidth, textStep, titleWidth, withColWidth, writeTextStep } from '../prefs.js';
import { ASKED } from '../views.js';
import { lsGet, lsSet, store } from './state.js';

// Whether the open drawer reflows the table (the page makes room for it) or
// overlays it: the desktop drawer, from REFLOW_PX up (review of TT-28, MF2),
// while the table beside it keeps its 752 px of the page's real content column
// (TT-31 x TT-40, prefs.js `reflows`), at every text step (TT-47).
// app.js puts it on the frame as `data-reflow`, the page's padding keys on that.
export function drawerReflows() {
  return store.selectedId !== null && !store.phone && store.windowWide && reflows(store.viewportW, drawerPx(), store.page);
}

// TT-39: the Author column is on the screen (prefs.js `authorShown`: it folds
// with Label, and on a table slot up to AUTHOR_PX). I asked has none: every
// task there is the reader's own, the column would say so on every row.
export function showAuthor() {
  if (store.phone || store.board === ASKED) return false;
  return authorShown({ narrow: store.narrow, slotWidth: store.slotWidth });
}

// The fold of the Label and Board columns (TT-25: the window up to
// NARROW_PX; TT-28: also the table's own width beside a drawer that
// reflows it, so the columns fold when the drawer takes its 480 px and come
// back when it closes; an overlaying drawer and a drawer-less page keep the
// window rule alone). The same px at every text step (TT-47).
function updateNarrow() {
  const beside = drawerReflows() && store.slotWidth > 0 && store.slotWidth <= NARROW_PX;
  store.narrow = store.windowNarrow || beside;
}

// ---------------------------------------------------------------- TT-31: the text size, the layout, the drawer's width

// localStorage through the guarded helpers (a blocked storage is a no-op).
const prefStore = { getItem: lsGet, setItem: lsSet };

// TT-31 x TT-40: the board page's own geometry, which the drawer's reflow rule
// measures the table's room with (prefs.js `tableRoom`): its width (the
// frame's, the scrollbar left out), its left padding (--page-x: the gutter, or
// the padding that centres the 1400 px column; the open drawer never moves it)
// and the gutter the reflow padding adds to the drawer (--gutter, rem at the
// fixed 16 px root, in px).
// Read off the page, not recomputed from the window, so the rule follows
// tokens.css. Called on a resize, a text step and whenever the table's slot
// changes size (the frame's first board paint, a scrollbar coming or going);
// the reflow itself only moves the right padding, so it cannot feed back.
function measurePage() {
  const page = document.querySelector('.tt-page');
  if (!page) return;
  const style = window.getComputedStyle(page);
  const width = page.clientWidth;
  const left = parseFloat(style.paddingLeft) || 0;
  const gutter = lengthPx(style.getPropertyValue('--gutter'));
  const now = store.page;
  if (now.width !== width || now.left !== left || now.gutter !== gutter) store.page = { width, left, gutter };
}

// The window's width against the layout bounds (prefs.js), the same px at
// every text step (TT-47): the phone list, the narrow desktop, the drawer's
// reflow.
function updateLayout() {
  store.viewportW = window.innerWidth;
  measurePage();
  const flags = layoutFlags(store.viewportW);
  store.phone = flags.phone;
  store.windowNarrow = flags.narrow;
  store.windowWide = flags.wide;
  updateNarrow();
}

function applyTextStep(step) {
  store.textStep = textStep(step);
  document.documentElement.setAttribute('data-text', store.textStep);
  updateLayout();
}

// The gear menu's text size: applied at once to the page's text (the type
// tokens), stored as this person's and as this browser's (the next first
// paint, boot.js).
export function setTextStep(step) {
  writeTextStep(prefStore, store.me ? store.me.id : null, step);
  applyTextStep(step);
}

// Signed in: the person's own text size (when they stored one in this
// browser) and drawer width.
function loadPrefs() {
  const id = store.me ? store.me.id : null;
  const step = readTextStep(prefStore, id);
  if (step !== store.textStep) applyTextStep(step);
  store.drawerWidth = id === null ? null : parseWidth(lsGet(drawerKey(id)));
  updateNarrow();
}

// The drawer's width on the screen (px): the person's, clamped to this
// window, else the default (--drawer-w).
export function drawerPx() {
  return drawerWidth(store.drawerWidth, store.viewportW || window.innerWidth);
}

export function drawerLimits() {
  return drawerBounds(store.viewportW || window.innerWidth);
}

// A new width from the drawer's edge (a drag step or a key); `persist` false
// while a drag is still moving (saveDrawerWidth stores it at the end).
export function setDrawerWidth(width, { persist = true } = {}) {
  store.drawerWidth = clampWidth(width, drawerLimits());
  if (persist) saveDrawerWidth();
  updateNarrow();
}

export function saveDrawerWidth() {
  if (store.me && store.drawerWidth !== null) lsSet(drawerKey(store.me.id), String(store.drawerWidth));
}

// A double-click on the edge: the default width, and nothing stored.
export function resetDrawerWidth() {
  store.drawerWidth = null;
  if (store.me) lsSet(drawerKey(store.me.id), null);
  updateNarrow();
}

function watchSlotWidth() {
  const slot = document.querySelector('.surface-slot');
  if (!slot || typeof ResizeObserver === 'undefined') return;
  const observer = new ResizeObserver((entries) => {
    for (const entry of entries) store.slotWidth = entry.contentRect.width;
    measurePage();
    updateNarrow();
  });
  observer.observe(slot);
}

// ---------------------------------------------------------------- TT-34: the column widths

function colsKeyNow() {
  return colsKey(store.me ? store.me.id : 0, store.board);
}

function loadCols() {
  store.cols = parseCols(lsGet(colsKeyNow()));
}

// A column's new width (a drag step, a key), null = back to the usual width;
// `persist` false while a drag is still moving (saveCols at its end).
// `titleNow`: the title's width as the change began (the first width set pins
// it there, prefs.js withColWidth).
export function setColWidth(key, width, { persist = true, titleNow = 0 } = {}) {
  store.cols = withColWidth(store.cols, key, width, titleNow);
  if (persist) saveCols();
}

// TT-34b: every width of this board back to the usual (the title flexible
// again, the stored key removed): Shift + double-click on any divider, or
// Shift + End on a focused one.
export function resetCols() {
  store.cols = {};
  saveCols();
}

export function saveCols() {
  lsSet(colsKeyNow(), colsToText(store.cols));
}

// The table's min-width and whether its sheet scrolls, from the header as
// drawn: every column but the title keeps its width in the fixed layout, the
// title takes what is left and never less than its minimum (prefs.js). With a
// width set (TT-34b) the title is pinned too and the table is exactly the sum
// of its columns (app.js tableStyle): it scrolls when that sum is wider.
export function fitTable() {
  const table = document.querySelector('.tt-table');
  const sheet = document.querySelector('.tt-sheet');
  if (!table || !sheet) return;
  let min = 0;
  let wide;
  if (titleWidth(store.cols) !== null) wide = table.getBoundingClientRect().width;
  else {
    const heads = [...table.querySelectorAll('thead th')].slice(1);
    const others = heads.reduce((sum, th) => sum + th.getBoundingClientRect().width, 0);
    min = Math.ceil(tableMinWidth(others));
    wide = min;
  }
  if (store.tableMin !== min) store.tableMin = min;
  const scrolls = wide > sheet.clientWidth + 0.5;
  if (store.sheetScrolls !== scrolls) store.sheetScrolls = scrolls;
}

export { loadCols, loadPrefs, updateLayout, updateNarrow, watchSlotWidth };
