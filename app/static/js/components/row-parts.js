// The parts at a row's edges: the subtasks toggle, the comment bubble, the paperclip
// (TT-20b), the row menu (TT-48: part of components.js).
import { translatePlural } from '../i18n.js';
import { DONE_STATUS, itemLabel, menuItems, placeMenu, REOPEN_STATUS } from '../rowmenu.js';
import { closeRowMenu, copyTaskLink, focusAfterLeave, openComments, openFiles, openRowMenu, openTask, patchTask, startSubtask, store, t } from '../store.js';
import { popLimits, rectOf, stepFocus } from './popover.js';

// ---------------------------------------------------------------- the subtasks toggle (TT-17)

// The chevron before a parent's title: right when its subtasks are hidden,
// down when they are shown. A 24 px slot (--tree-slot) stands before EVERY
// top-level title, so titles align whether or not a row has the chevron
// (Monday keeps the slot on every item too). `controls`: the id of the first
// row of the shown block (`tt-kids-<id>`), only while that row exists (review
// of TT-17, S4: the attribute pointed at nothing).
export const Toggle = {
  name: 'Toggle',
  props: { expanded: Boolean, id: { type: Number, required: true }, controls: { type: String, default: null } },
  emits: ['toggle'],
  setup() {
    return { t };
  },
  computed: {
    label() {
      return t(this.expanded ? 'tree.collapse' : 'tree.expand');
    },
  },
  template: `<button type="button" class="tt-toggle" :aria-expanded="expanded ? 'true' : 'false'" :aria-label="label" :title="label" :aria-controls="controls" @click.stop="$emit('toggle')" @dblclick.stop @mousedown.stop><svg class="tt-chevron" viewBox="0 0 10 10" aria-hidden="true"><path d="M3.5 2 6.5 5 3.5 8"/></svg></button>`,
};

// ---------------------------------------------------------------- TT-34: the comment bubble

// A speech bubble at the right edge of the title (every row, nested rows, the
// phone blocks): muted with no number while the task has no comments, in ink
// with the count once it has one; its tooltip says how many ("3 comments",
// the plural rules of UK / RU). A click opens the drawer scrolled to the
// comments. Not a Tab stop of its own (a row already has four): the title
// opens the same drawer and the label names the count.
export const Bubble = {
  name: 'Bubble',
  props: { id: { type: Number, required: true }, count: { type: Number, default: 0 } },
  computed: {
    tip() {
      return this.count > 0 ? translatePlural(store.lang, 'bubble.count', this.count) : t('bubble.none');
    },
  },
  methods: {
    open() {
      openComments(this.id);
    },
  },
  template: `<button type="button" class="tt-bubble" tabindex="-1" :data-has="count > 0 ? '' : null" :title="tip" :aria-label="tip" @click.stop="open" @dblclick.stop><svg viewBox="0 0 16 16" aria-hidden="true"><path d="M3.5 3h9A1.5 1.5 0 0 1 14 4.5v5.5a1.5 1.5 0 0 1-1.5 1.5H8l-3 2.5v-2.5H3.5A1.5 1.5 0 0 1 2 10V4.5A1.5 1.5 0 0 1 3.5 3z"/></svg><span v-if="count > 0" class="tt-bubble-n">{{ count }}</span></button>`,
};

// ---------------------------------------------------------------- TT-20b: the paperclip

// The Bubble's sibling, shown only while the task has files (its own and its comments',
// `attachments_count`): a stroked paperclip in ink with the count, the tooltip "3 files" (the
// plural rules of UK / RU); a click opens the drawer at the files. Not a Tab stop, as the Bubble.
export const Clip = {
  name: 'Clip',
  props: { id: { type: Number, required: true }, count: { type: Number, default: 0 } },
  computed: {
    tip() {
      return translatePlural(store.lang, 'clip.count', this.count);
    },
  },
  methods: {
    open() {
      openFiles(this.id);
    },
  },
  template: `<button type="button" class="tt-clip" tabindex="-1" :title="tip" :aria-label="tip" @click.stop="open" @dblclick.stop><svg viewBox="0 0 16 16" aria-hidden="true"><path d="M13.5 7.5 8.1 12.9a3.2 3.2 0 0 1-4.5-4.5L9 3a2.1 2.1 0 0 1 3 3l-5.3 5.3a1 1 0 0 1-1.5-1.5L10 5"/></svg><span class="tt-bubble-n">{{ count }}</span></button>`,
};

// ---------------------------------------------------------------- TT-34: the row menu

// The `⋯` at a row's end (shown on the row's hover and focus; always on the
// phone block): opens the row menu under it, its right edge on the button's.
// Not a Tab stop on the table (Shift+F10 / the Menu key open the same menu from
// the row). TT-63 (R4): on the phone block (`tabbable`) it is one, the card has no
// row to press Shift+F10 on: Tab reaches it, Enter or Space opens the menu, and
// the menu opened from the keyboard gives the focus back to it (Escape, Tab, a
// pick that stays); opened by a tap or a click, back to the block as before.
export const RowMore = {
  name: 'RowMore',
  props: { id: { type: Number, required: true }, tabbable: Boolean },
  setup() {
    return { t };
  },
  computed: {
    open() {
      return Boolean(store.rowMenu && store.rowMenu.id === this.id);
    },
  },
  methods: {
    toggle(event) {
      if (this.open) closeRowMenu({ focus: true });
      else openRowMenu(this.id, rectOf(event.currentTarget), { align: 'end', back: this.tabbable && event.detail === 0 ? 'more' : null });
    },
  },
  template: `<button type="button" class="tt-row-more" :tabindex="tabbable ? null : '-1'" :data-id="id" :data-open="open ? '' : null" aria-haspopup="menu" :aria-expanded="open ? 'true' : 'false'" :aria-label="t('rowmenu.more')" :title="t('rowmenu.more')" @click.stop="toggle" @dblclick.stop><svg viewBox="0 0 16 16" aria-hidden="true"><circle cx="3" cy="8" r="1.4"/><circle cx="8" cy="8" r="1.4"/><circle cx="13" cy="8" r="1.4"/></svg></button>`,
};

// The menu itself, one on the page (app.js), keyed by each open: Open, Comments
// (TT-69), Copy link, Create subtask, Mark done / Reopen, Delete (rowmenu.js `menuItems`),
// placed by the popover rules at the pointer or under its control. The arrow
// keys walk it, Escape and Tab close it with the focus back on the row, a
// click outside closes it.
export const RowMenu = {
  name: 'RowMenu',
  setup() {
    return { t };
  },
  data() {
    return { left: 0, top: 0, ready: false };
  },
  computed: {
    menu() {
      return store.rowMenu;
    },
    task() {
      const id = this.menu.id;
      return store.tasks.find((task) => task.id === id) || (store.detail && store.detail.id === id ? store.detail : null);
    },
    items() {
      return this.task ? menuItems(this.task, { me: store.me, tab: store.tab }) : [];
    },
    labels() {
      const out = {};
      for (const item of this.items) out[item] = itemLabel(item, this.task, t);
      return out;
    },
    style() {
      return { left: `${this.left}px`, top: `${this.top}px`, visibility: this.ready ? null : 'hidden' };
    },
  },
  mounted() {
    this.place();
    document.addEventListener('mousedown', this.onOutside, true);
    window.addEventListener('resize', this.onResize);
    this.$nextTick(() => {
      const first = this.$el.querySelector('[role="menuitem"]');
      if (first) first.focus({ preventScroll: true });
    });
  },
  beforeUnmount() {
    document.removeEventListener('mousedown', this.onOutside, true);
    window.removeEventListener('resize', this.onResize);
  },
  methods: {
    place() {
      const el = this.$el;
      const origin = (el.offsetParent || document.body).getBoundingClientRect();
      const box = el.getBoundingClientRect();
      const at = placeMenu(this.menu.anchor, { width: box.width, height: box.height }, popLimits(el), { align: this.menu.align });
      this.left = at.left - origin.left;
      this.top = at.top - origin.top;
      this.ready = true;
    },
    onOutside(event) {
      const target = event.target;
      if (!(target instanceof Element) || this.$el.contains(target)) return;
      if (target.closest(`.tt-row-more[data-id="${this.menu.id}"]`)) return; // its own button toggles
      closeRowMenu();
    },
    onResize() {
      closeRowMenu();
    },
    onKey(event) {
      if (event.key === 'Escape' || event.key === 'Tab') {
        event.preventDefault();
        event.stopPropagation();
        closeRowMenu({ focus: true });
        return;
      }
      stepFocus(event, [...this.$el.querySelectorAll('[role="menuitem"]')]);
    },
    pick(item) {
      const task = this.task;
      if (!task) return;
      const id = task.id;
      const stays = item === 'copy' || item === 'done' || item === 'reopen';
      closeRowMenu({ focus: stays });
      if (item === 'open') openTask(id);
      else if (item === 'comments') openComments(id); // the drawer at the comments, the focus in the box (TT-69, #4c)
      else if (item === 'copy') copyTaskLink(id);
      else if (item === 'subtask') startSubtask(id);
      else if (item === 'done' || item === 'reopen') {
        focusAfterLeave(id); // review S4: the row may leave the list, the focus goes to its neighbour
        patchTask(id, { status: item === 'done' ? DONE_STATUS : REOPEN_STATUS });
      } else if (item === 'delete') {
        const opened = store.selectedId !== id; // review S3: Cancel closes the drawer the menu opened
        openTask(id);
        store.confirmDelete = true;
        store.menuDelete = { id, opened };
      }
    },
  },
  template: `<div class="tt-pop tt-rowmenu" role="menu" :aria-label="t('rowmenu.label', { id: menu.id })" :data-for="menu.id" :style="style" @keydown="onKey" @contextmenu.prevent><button v-for="item in items" :key="item" type="button" role="menuitem" tabindex="-1" class="tt-opt tt-rowmenu-item" :data-item="item" :data-destructive="item === 'delete' ? '' : null" @click="pick(item)">{{ labels[item] }}</button></div>`,
};
