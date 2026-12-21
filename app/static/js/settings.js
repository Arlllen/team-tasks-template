// The person's settings on the page (TT-31): the gear in the header and its
// menu (TT-52: the person's name first, it opens the "Your name" dialog of
// components/name.js; the text size, the agent kit with the person's key inside: TT-41 took
// the separate API token entry and its dialog out, one zip is the one door),
// and the task drawer's resizable left edge. The maths and the storage rules
// are pure in prefs.js; the state and the writes are in store.js
// (setTextStep, downloadKit, setDrawerWidth, ...). TT-67: the Notifications section
// (the mode for everyone; "Where" once Teams is there for the person), store/me.js.
// TT-74: each option group is one row, its head and a segmented control (OptionRow).
import { menuOpen, placePopover, toggleMenu } from './components.js';
import { LockMark } from './components/board.js';
import { openViewers } from './components/viewers.js';
import { gearChoices, holdShift, keyWidth, lengthPx, segmentStep, segmentStop } from './prefs.js';
import { intendedPath } from './views.js';
import {
  downloadKit,
  openBoardsDialog,
  openTeamDialog,
  drawerLimits,
  drawerPx,
  openNameDialog,
  resetDrawerWidth,
  saveDrawerWidth,
  setDrawerWidth,
  setNotifyMode,
  setNotifyOutlets,
  setTextStep,
  store,
  t,
} from './store.js';

const on = (flag) => (flag ? '' : null); // a boolean data-* attribute

// Where the focus goes back to when the menu closes.
export function focusGear() {
  window.setTimeout(() => {
    const gear = document.querySelector('.tt-gear');
    if (gear) gear.focus({ preventScroll: true });
  }, 0);
}

// ---------------------------------------------------------------- glyphs

// A gear drawn with the text colour (never a brand mark; owner, 2026-09-24).
export const GearIcon = {
  name: 'GearIcon',
  template: `<svg class="tt-gear-glyph" viewBox="0 0 24 24" aria-hidden="true"><path d="M19.2 10.1L21.9 10.3L21.9 13.7L19.2 13.9L18.4 15.7L20.2 17.8L17.8 20.2L15.7 18.4L13.9 19.2L13.7 21.9L10.3 21.9L10.1 19.2L8.3 18.4L6.2 20.2L3.8 17.8L5.6 15.7L4.8 13.9L2.1 13.7L2.1 10.3L4.8 10.1L5.6 8.3L3.8 6.2L6.2 3.8L8.3 5.6L10.1 4.8L10.3 2.1L13.7 2.1L13.9 4.8L15.7 5.6L17.8 3.8L20.2 6.2L18.4 8.3Z"/><circle cx="12" cy="12" r="3.2"/></svg>`,
};

// The agent kit's row: a plain robot head (the contract's neutral icon; not
// the Claude or Anthropic mark).
const RobotIcon = {
  name: 'RobotIcon',
  template: `<svg class="tt-gear-icon" viewBox="0 0 24 24" aria-hidden="true"><rect x="5" y="8" width="14" height="11" rx="2.5"/><path d="M12 8V4.5M3 12.5v3M21 12.5v3M10 16.2h4"/><circle cx="12" cy="3.6" r="1"/><circle cx="9.4" cy="12.6" r="1"/><circle cx="14.6" cy="12.6" r="1"/></svg>`,
};

// TT-102: the Microsoft row: four squares, stroked like the robot.
const MicrosoftIcon = {
  name: 'MicrosoftIcon',
  template: `<svg class="tt-gear-icon" viewBox="0 0 24 24" aria-hidden="true"><rect x="4" y="4" width="7" height="7"/><rect x="13" y="4" width="7" height="7"/><rect x="4" y="13" width="7" height="7"/><rect x="13" y="13" width="7" height="7"/></svg>`,
};

// TT-102: the Microsoft sign-in's start, carrying the place `search` names (the dashboard's
// four place keys, views.js intendedPath); the server checks `next` again.
export function microsoftUrl(search) {
  const next = intendedPath(new URLSearchParams(search));
  return next ? `/auth/microsoft?next=${encodeURIComponent(next)}` : '/auth/microsoft';
}

// TT-104: the Boards row: three columns, stroked like the robot.
const BoardsIcon = {
  name: 'BoardsIcon',
  template: `<svg class="tt-gear-icon" viewBox="0 0 24 24" aria-hidden="true"><rect x="3.5" y="4.5" width="17" height="15" rx="2"/><path d="M9.2 4.5v15M14.8 4.5v15"/></svg>`,
};

// TT-107: the Team page row: two heads and shoulders, stroked like the robot.
const TeamIcon = {
  name: 'TeamIcon',
  template: `<svg class="tt-gear-icon" viewBox="0 0 24 24" aria-hidden="true"><circle cx="9" cy="8.5" r="3"/><path d="M3.5 19c.6-3.2 2.8-5 5.5-5s4.9 1.8 5.5 5"/><circle cx="16.5" cy="9.5" r="2.5"/><path d="M16 14.1c2.4-.2 4.1 1.4 4.6 4.4"/></svg>`,
};

// TT-52: the Name row: a head and shoulders, stroked like the robot.
const PersonIcon = {
  name: 'PersonIcon',
  template: `<svg class="tt-gear-icon" viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="8" r="3.8"/><path d="M4.5 20c1.1-4 4-6 7.5-6s6.4 2 7.5 6"/></svg>`,
};

// ---------------------------------------------------------------- TT-74: an option row

// The data-* attribute a row's cells carry their value in.
const CELL_ATTR = { text: 'data-step', mode: 'data-mode', outlets: 'data-outlets' };

// One option group of the gear as one row (TT-74, the owner: "one row: aa - Aa - AA, and a
// second row: Mine - All - Off"): the group's head on the left and a segmented control of three
// cells sharing the right half, a radio group (`role="radiogroup"` labelled by the head, each
// cell a `radio` with `aria-checked`). A cell shows its short label (the text size: the glyph);
// its full name is its aria-label and title. The chosen cell is filled, as the ticked option was.
// The keyboard is the radio group's (prefs.js segmentStep): the arrows move the choice within
// the row (each move a pick, as a click), Enter and Space pick the focused cell (its own click),
// Tab leaves the row: one Tab stop per row, the roving tabindex (segmentStop). A pick is emitted
// as `pick(value)`; the menu saves it.
const OptionRow = {
  name: 'OptionRow',
  props: {
    row: { type: String, required: true }, // 'text' | 'mode' | 'outlets' (prefs.js GEAR_ROWS)
    head: { type: String, required: true },
    headId: { type: String, required: true },
    current: { type: String, default: null },
  },
  emits: ['pick'],
  data() {
    return { focused: null };
  },
  computed: {
    choices() {
      return gearChoices(this.row, (key) => t(key));
    },
    stop() {
      return segmentStop(
        this.choices.map((choice) => choice.value),
        this.current,
        this.focused,
      );
    },
  },
  methods: {
    cell(choice, index) {
      const chosen = choice.value === this.current;
      return {
        [CELL_ATTR[this.row]]: choice.value,
        'aria-checked': chosen ? 'true' : 'false',
        'data-selected': on(chosen),
        tabindex: index === this.stop ? 0 : -1,
        'aria-label': choice.long,
        title: choice.long,
      };
    },
    key(event, index) {
      const next = segmentStep(this.choices.length, index, event.key);
      if (next === null) return;
      event.preventDefault();
      event.stopPropagation(); // the menu's own Up / Down walk stays out of the row
      this.focused = next;
      const cell = this.$el.querySelectorAll('[role="radio"]')[next];
      if (cell) cell.focus();
      this.$emit('pick', this.choices[next].value);
    },
    leave(event) {
      if (!this.$el.contains(event.relatedTarget)) this.focused = null;
    },
  },
  template: `<div class="tt-gear-row" :data-row="row"><span class="tt-gear-head" :id="headId">{{ head }}</span><div class="tt-seg" role="radiogroup" :aria-labelledby="headId" @focusout="leave"><button v-for="(choice, index) in choices" :key="choice.value" class="tt-seg-cell" type="button" role="radio" v-bind="cell(choice, index)" @focus="focused = index" @keydown="key($event, index)" @click="$emit('pick', choice.value)"><span class="tt-seg-text">{{ choice.short }}</span></button></div></div>`,
};

// ---------------------------------------------------------------- the gear and its menu

// The menu: a compact popover under the gear, placed by the helper every
// menu uses (hugged to the gear's right edge, pinned inside the window on the
// phone). The kit is an action (its caption says the key is inside: keep it
// private). Escape closes the menu and gives the focus back to the gear.
// TT-52: the first row is the person's name ("Name", the current name under it), which opens
// the "Your name" dialog the bar's name opens; the focus comes back to the gear after it.
// TT-74 (the owner: the options took a lot of vertical room): the text size and the
// Notifications are one row each (OptionRow), between the Name row and the kit; the focus
// opens on the current text size. The menu stays open while the size changes (the person sees
// the board grow behind it) and is placed again, its right edge kept where it was (the bar's
// text moves the gear) and the rows at their height (the Name row keeps its own, app.css), so
// the row under the pointer does not move. TT-67: the mode for everyone; "Where" (Telegram /
// Teams / both) a row of its own only when the server has Teams and the person's chat is
// connected (`me.teams`), else nothing about Teams at all. A pick fills its cell at once and is
// saved (`PATCH /api/me`); a refusal puts it back with the error toast. Up / Down walk the
// menu's stops (the Name row, each row's Tab stop, the kit) from the Name and kit rows; inside
// a row the arrows move its choice.
export const GearMenu = {
  name: 'GearMenu',
  components: { BoardsIcon, LockMark, MicrosoftIcon, OptionRow, PersonIcon, RobotIcon, TeamIcon },
  setup() {
    return { t, store, on };
  },
  data() {
    return { align: null, side: null, shift: 0 };
  },
  computed: {
    popStyle() {
      return this.shift ? { '--pop-shift': `${this.shift}px` } : null;
    },
    mode() {
      return store.me ? store.me.notify_mode : null;
    },
    outlets() {
      return store.me ? store.me.notify_outlets : null;
    },
    // TT-104: the admin's Boards window.
    admin() {
      return Boolean(store.me && store.me.role === 'admin');
    },
    // TT-93: the admin's "Who sees <board>", one item per private board.
    privateBoards() {
      return store.me && store.me.role === 'admin' ? store.boards.filter((board) => board.private) : [];
    },
    // TT-102: the Microsoft row, only with the sign-in on: the connected account's email,
    // else the link that connects one (the same sign-in, made while signed in).
    microsoft() {
      const ms = store.me && store.me.microsoft;
      if (!ms || !ms.available) return null;
      return { email: typeof ms.email === 'string' && ms.email ? ms.email : null, href: microsoftUrl(window.location.search) };
    },
    // "Where" is offered only with Teams on the server and the person's chat connected.
    where() {
      const teams = store.me && store.me.teams;
      return Boolean(teams && teams.available && teams.linked);
    },
  },
  watch: {
    // A new size changes the menu's own size: place it again from scratch.
    'store.textStep'() {
      this.place();
    },
  },
  created() {
    this.hold = null; // the menu's right edge before a size change (TT-74), px
  },
  mounted() {
    this.place();
    const current = this.$el.querySelector('[role="radio"][aria-checked="true"]');
    if (current) current.focus({ preventScroll: true });
  },
  methods: {
    place() {
      const hold = this.hold;
      this.hold = null;
      Object.assign(this, { align: null, side: null, shift: 0 });
      this.$nextTick(() => {
        Object.assign(this, placePopover(this.$el));
        if (typeof hold === 'number') this.$nextTick(() => this.keep(hold));
      });
    },
    // TT-74: after a size change the menu's right edge goes back where it was, inside the gutters.
    keep(right) {
      const root = window.getComputedStyle(document.documentElement);
      const gutter = lengthPx(root.getPropertyValue('--gutter-compact'), parseFloat(root.fontSize) || 16);
      const delta = holdShift(this.$el.getBoundingClientRect(), right, gutter, document.documentElement.clientWidth - gutter);
      if (delta) this.shift += delta;
    },
    pick(step) {
      if (step !== store.textStep) this.hold = this.$el.getBoundingClientRect().right; // the same step is stored again, nothing moves
      setTextStep(step);
    },
    pickMode(mode) {
      setNotifyMode(mode);
    },
    pickOutlets(outlets) {
      setNotifyOutlets(outlets);
    },
    // Up / Down walk the menu's stops, as in a menu: the Name row, each option row's Tab stop,
    // the kit (a row keeps its own arrows); Escape closes it.
    walk(event) {
      const items = [...this.$el.querySelectorAll('.tt-gear-item:not([data-static]), .tt-seg-cell[tabindex="0"]')];
      const at = items.indexOf(document.activeElement);
      const next = event.key === 'ArrowDown' ? at + 1 : at - 1;
      const target = items[(next + items.length) % items.length];
      if (target) target.focus();
    },
    close() {
      store.menu = null;
      focusGear();
    },
    rename() {
      openNameDialog('gear'); // closes this menu
    },
    boards() {
      openBoardsDialog(this.$el.closest('[data-menu-anchor]')?.querySelector('.tt-gear')); // closes this menu
    },
    team() {
      openTeamDialog(this.$el.closest('[data-menu-anchor]')?.querySelector('.tt-gear')); // closes this menu
    },
    viewers(slug) {
      openViewers(slug); // closes this menu
    },
    kit(event) {
      if (event.ctrlKey || event.metaKey || event.shiftKey || event.button === 1) return; // the browser's own download of the link
      event.preventDefault();
      store.menu = null;
      focusGear();
      downloadKit();
    },
  },
  template: `<div class="tt-pop tt-gear-pop" role="dialog" :aria-label="t('gear.label')" :data-align="align" :data-side="side" :data-shift="on(shift)" :style="popStyle" @mousedown.stop @keydown.down.prevent="walk" @keydown.up.prevent="walk" @keydown.esc.stop.prevent="close">
  <button class="tt-opt tt-gear-item" type="button" data-action="name" aria-haspopup="dialog" @click="rename"><PersonIcon/><span class="tt-gear-text"><span class="tt-gear-name">{{ t('name.gear') }}</span><span class="tt-gear-hint tt-gear-me">{{ store.me ? store.me.name : '' }}</span></span></button>
  <hr class="tt-gear-rule">
  <OptionRow row="text" head-id="tt-gear-text" :head="t('gear.textSize')" :current="store.textStep" @pick="pick"/>
  <div class="tt-gear-notify" data-section="notify">
    <OptionRow row="mode" head-id="tt-gear-notify" :head="t('gear.notify')" :current="mode" @pick="pickMode"/>
    <OptionRow v-if="where" row="outlets" head-id="tt-gear-where" :head="t('gear.where')" :current="outlets" @pick="pickOutlets"/>
  </div>
  <template v-if="admin"><hr class="tt-gear-rule"><button class="tt-opt tt-gear-item" type="button" data-action="boards" aria-haspopup="dialog" @click="boards"><BoardsIcon/><span class="tt-gear-text"><span class="tt-gear-name">{{ t('boards.gear') }}</span><span class="tt-gear-hint">{{ t('boards.hint') }}</span></span></button><button class="tt-opt tt-gear-item" type="button" data-action="team" aria-haspopup="dialog" @click="team"><TeamIcon/><span class="tt-gear-text"><span class="tt-gear-name">{{ t('team.gear') }}</span><span class="tt-gear-hint">{{ t('team.hint') }}</span></span></button></template>
  <template v-if="privateBoards.length"><hr class="tt-gear-rule"><button v-for="board in privateBoards" :key="board.slug" class="tt-opt tt-gear-item" type="button" data-action="viewers" aria-haspopup="dialog" @click="viewers(board.slug)"><LockMark/><span class="tt-gear-text"><span class="tt-gear-name">{{ t('viewers.gear', { board: board.name }) }}</span><span class="tt-gear-hint">{{ t('viewers.hint') }}</span></span></button></template>
  <template v-if="microsoft"><hr class="tt-gear-rule"><div v-if="microsoft.email" class="tt-opt tt-gear-item" data-action="microsoft" data-static><MicrosoftIcon/><span class="tt-gear-text"><span class="tt-gear-name">{{ t('gear.msConnected') }}</span><span class="tt-gear-hint">{{ microsoft.email }}</span></span></div><a v-else class="tt-opt tt-gear-item" :href="microsoft.href" data-action="microsoft"><MicrosoftIcon/><span class="tt-gear-text"><span class="tt-gear-name">{{ t('gear.msConnect') }}</span><span class="tt-gear-hint">{{ t('gear.msHint') }}</span></span></a></template>
  <hr class="tt-gear-rule">
  <a class="tt-opt tt-gear-item" href="/api/agent-kit" download data-action="kit" @click="kit"><RobotIcon/><span class="tt-gear-text"><span class="tt-gear-name">{{ t('gear.kit') }}</span><span class="tt-gear-hint">{{ t('gear.kitHint') }}</span></span></a>
</div>`,
};

// The gear itself: an icon-only button after the person's name, named
// "Settings" in the person's language, reachable with Tab.
export const Gear = {
  name: 'Gear',
  components: { GearIcon, GearMenu },
  setup() {
    return { t, menuOpen };
  },
  methods: {
    toggle() {
      toggleMenu('gear', 'bar');
    },
  },
  template: `<span class="tt-gear-anchor" data-menu-anchor><button class="tt-gear" type="button" :aria-label="t('gear.label')" :title="t('gear.label')" aria-haspopup="dialog" :aria-expanded="menuOpen('gear', 'bar') ? 'true' : 'false'" @click="toggle"><GearIcon/></button><GearMenu v-if="menuOpen('gear', 'bar')"/></span>`,
};

// ---------------------------------------------------------------- the drawer's edge

// The drawer's left edge is a grab handle (the window-splitter pattern: a
// focusable separator with its value in px). Mouse: drag it; the width
// follows live (the page's reflow with it) and is stored when the drag ends.
// Keyboard: Left / Right move the edge 24 px, Home / End go to the narrowest
// / the widest; every key stores. A double-click brings the default back
// (and forgets the stored width). The phone sheet has no edge.
export const DrawerGrip = {
  name: 'DrawerGrip',
  setup() {
    return { t, store };
  },
  data() {
    return { start: null };
  },
  computed: {
    width() {
      return drawerPx();
    },
    limits() {
      return drawerLimits();
    },
  },
  methods: {
    down(event) {
      if (event.button !== 0) return;
      event.preventDefault();
      this.start = { x: event.clientX, width: this.width, moved: false };
      this.$el.setPointerCapture(event.pointerId);
      this.$el.focus({ preventScroll: true });
      store.resizing = true;
    },
    move(event) {
      if (!this.start) return;
      const width = this.start.width + (this.start.x - event.clientX);
      if (!this.start.moved && Math.abs(width - this.start.width) < 1) return;
      this.start.moved = true;
      setDrawerWidth(width, { persist: false });
    },
    up(event) {
      if (!this.start) return;
      const moved = this.start.moved;
      this.start = null;
      store.resizing = false;
      if (this.$el.hasPointerCapture(event.pointerId)) this.$el.releasePointerCapture(event.pointerId);
      if (moved) saveDrawerWidth();
    },
    key(event) {
      const width = keyWidth(event.key, this.width, this.limits);
      if (width === null) return;
      event.preventDefault();
      setDrawerWidth(width);
    },
    reset() {
      resetDrawerWidth();
    },
  },
  template: `<div class="tt-drawer-grip" role="separator" tabindex="0" aria-orientation="vertical" aria-controls="tt-drawer" :aria-label="t('drawer.resize')" :title="t('drawer.resizeHint')" :aria-valuenow="width" :aria-valuemin="limits.min" :aria-valuemax="limits.max" :aria-valuetext="width + ' px'" @pointerdown="down" @pointermove="move" @pointerup="up" @pointercancel="up" @keydown="key" @dblclick="reset"></div>`,
};
