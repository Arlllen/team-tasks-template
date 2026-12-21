// The table's head: the header cells, the column dividers, the row's drag grip
// (TT-48: part of components.js).
import { beginDrag } from '../drag.js';
import { COL_MIN, fillTitle, keyCol, titleWidth } from '../prefs.js';
import { fitTable, resetCols, saveCols, setColWidth, store, t } from '../store.js';

// ---------------------------------------------------------------- the table's head

// One header cell (TT-25): the column's name, a class per column for the
// stylesheet (`tt-th-status` is centred). TT-26: a sortable header is a
// button; the sorted one carries `data-sorted` (asc / desc, the highlight),
// `aria-sort`, and an arrow up or down after its name.
// TT-34: the divider at a header cell's right edge, a grab handle (the
// window-splitter pattern of the drawer's edge, TT-31): dragging it resizes
// the column to its left. TT-34b (Monday's rule): the divider follows the
// pointer, that column changes by the pointer's delta, the columns to its
// right shift, nothing else changes (the title is pinned once a width is set,
// prefs.js). A double-click brings the usual width back; Shift + double-click
// brings every column of the board back (the title flexible again). The width
// is saved when the drag ends (per person, per board). TT-69 (UX round 3, F5:
// the six grips were six Tab stops, 34 to the first title): the divider is a
// pointer handle only (`tabindex="-1"`); the keyboard resizes a column from its
// header's sort button with Alt: Alt+Left / Alt+Right move it 8 px, Alt+Home /
// Alt+End go to the column's minimum and its usual width (the title's: what
// fills the sheet), Alt+Shift+End brings every column back (prefs.js `keyCol`),
// named in the button's `aria-keyshortcuts`.
const HEAD_COL = { title: 'title', status: 'status', people: 'assignees', author: 'author', label: 'label' };
const RESIZE_KEYS = 'Alt+ArrowLeft Alt+ArrowRight Alt+Home Alt+End Alt+Shift+End';

function headWidth(key) {
  const cols = key === 'date' ? ['deadline', 'closed'] : [HEAD_COL[key]];
  const th = cols.map((col) => document.querySelector(`.tt-table thead th[data-col="${col}"]`)).find(Boolean);
  return th ? th.getBoundingClientRect().width : 0;
}

// The column `col` at `width` px (null: its usual width; the title's usual width
// beside set widths fills the sheet). `titleNow`: the title as the change began.
function applyWidth(col, width, { persist = true, titleNow = headWidth('title') } = {}) {
  let title = titleNow;
  if (col === 'title' && width === null) {
    const table = document.querySelector('.tt-table');
    const sheet = document.querySelector('.tt-sheet');
    if (table && sheet) title = fillTitle(titleNow, table.getBoundingClientRect().width, sheet.clientWidth);
  }
  setColWidth(col, width, { persist, titleNow: title });
}

// A key that resizes the column `col` (TT-69: Alt with an arrow, Home or End on the
// header's sort button): true when it was one.
function resizeByKey(event, col) {
  if (!event.altKey || event.ctrlKey || event.metaKey) return false;
  const next = keyCol(event.key, col, headWidth(col));
  if (next === undefined) return false;
  event.preventDefault();
  event.stopPropagation();
  if (event.key === 'End' && event.shiftKey) resetCols();
  else applyWidth(col, next);
  return true;
}

export const ColGrip = {
  name: 'ColGrip',
  props: { col: { type: String, required: true }, label: { type: String, default: '' } },
  setup() {
    return { t };
  },
  computed: {
    valueNow() {
      return this.col === 'title' ? titleWidth(store.cols) : store.cols[this.col] || null;
    },
    min() {
      return COL_MIN[this.col];
    },
  },
  methods: {
    apply(width, options) {
      applyWidth(this.col, width, options);
    },
    down(event) {
      if (event.button !== 0) return;
      event.preventDefault();
      event.stopPropagation();
      const startX = event.clientX;
      const start = headWidth(this.col);
      const titleNow = headWidth('title');
      let moved = false;
      store.colResizing = this.col;
      // the column to the left by exactly the pointer's delta (a click that
      // does not move, the first half of a double-click, sets nothing)
      const move = (e) => {
        const dx = e.clientX - startX;
        if (!moved && dx === 0) return;
        moved = true;
        this.apply(start + dx, { persist: false, titleNow });
      };
      const up = () => {
        window.removeEventListener('pointermove', move);
        window.removeEventListener('pointerup', up);
        window.removeEventListener('pointercancel', up);
        store.colResizing = null;
        if (moved) saveCols();
        fitTable();
      };
      window.addEventListener('pointermove', move);
      window.addEventListener('pointerup', up);
      window.addEventListener('pointercancel', up);
    },
    reset(event) {
      if (event && event.shiftKey) resetCols();
      else this.apply(null);
    },
  },
  template: `<span class="tt-col-grip" role="separator" aria-orientation="vertical" tabindex="-1" :data-col="col" :aria-label="t('col.resize', { col: label })" :title="t('col.resizeHint')" :aria-valuenow="valueNow" :aria-valuemin="min" @pointerdown="down" @dblclick.stop.prevent="reset" @click.stop></span>`,
};

export const HeadCell = {
  name: 'HeadCell',
  components: { ColGrip },
  props: {
    col: { type: String, required: true },
    label: { type: String, default: '' },
    sortable: Boolean,
    sort: { type: Object, default: null }, // the view's active sort { key, dir }
    resize: { type: String, default: null }, // TT-34: the width key its right divider drags (prefs.js COL_MIN)
  },
  emits: ['sort'],
  setup() {
    return { t, RESIZE_KEYS };
  },
  computed: {
    active() {
      return Boolean(this.sortable && this.sort && this.sort.key === this.col);
    },
    dir() {
      return this.active ? this.sort.dir : null;
    },
  },
  methods: {
    onKey(event) {
      if (this.resize) resizeByKey(event, this.resize);
    },
  },
  // The arrow is on every sortable header: faint on hover and focus (what a
  // click will do: ascending), solid in the accent once the sort is on (UX
  // round 1: "nothing said a header is clickable").
  template: `<th :class="'tt-th-' + col" :data-col="col" :data-sorted="dir" :aria-sort="active ? (dir === 'asc' ? 'ascending' : 'descending') : null"><button v-if="sortable" type="button" class="tt-sort" :title="t('sort.by', { col: label })" :aria-keyshortcuts="resize ? RESIZE_KEYS : null" @click="$emit('sort')" @keydown="onKey"><span class="tt-sort-label"><slot>{{ label }}</slot></span><svg class="tt-sort-arrow" viewBox="0 0 10 10" aria-hidden="true"><path :d="dir === 'desc' ? 'M2 3.5 5 6.5 8 3.5' : 'M2 6.5 5 3.5 8 6.5'"/></svg></button><slot v-else>{{ label }}</slot><ColGrip v-if="resize" :col="resize" :label="label"/></th>`,
};

// The six-dot grip at the left of a row (TT-26): shown on hover and focus,
// a mouse handle (the keyboard moves the focused row with Alt+Arrow, which
// the title link names in aria-keyshortcuts); its hit box is 27 x 40 px,
// reaching into the page gutter left of the table (review of TT-26B, MF1).
export const Grip = {
  name: 'Grip',
  props: { id: { type: Number, required: true } },
  setup() {
    return { t };
  },
  methods: {
    down(event) {
      beginDrag(event, this.id);
    },
  },
  template: `<span class="tt-grip" role="img" :aria-label="t('order.grip')" :title="t('order.grip')" @mousedown="down" @click.stop><svg viewBox="0 0 6 14" aria-hidden="true"><circle cx="1.5" cy="2" r="1.3"/><circle cx="4.5" cy="2" r="1.3"/><circle cx="1.5" cy="7" r="1.3"/><circle cx="4.5" cy="7" r="1.3"/><circle cx="1.5" cy="12" r="1.3"/><circle cx="4.5" cy="12" r="1.3"/></svg></span>`,
};
