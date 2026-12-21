// The pickers: the status and people menus, the label list and its typing, the
// date picker (TT-48: part of components.js).
import { addDays, addMonths, monthGrid, parseDateInput, partsOf } from '../calendar.js';
import { formatDateFull, peopleMatch, todayIso } from '../format.js';
import { REPEATING, statusColor, statusKind, statusList, statusTitle } from '../statuses.js';
import { boardOf, openStatusesDialog, personName, store, t } from '../store.js';
import { boardPeople } from '../views.js';
import { Disc, Tick } from './faces.js';
import { menuOpen, on, placed, returnsFocus, stepFocus } from './popover.js';

// ---------------------------------------------------------------- pickers

// TT-33 (F7): the menu takes the focus on its current option; Up / Down (with
// wrap), Home / End move it, Enter or Space picks, Escape closes; the focus
// then returns to the trigger (`placed`). TT-38b: the options are the list's
// statuses in its order (statuses.js; the team's own as typed, in their colour,
// a long name cut in the block and whole in its tooltip); the last line, "New
// status", is not a status: reached with the same arrows, Enter or a click opens
// the Statuses window (components/statuses.js), which gives the focus back to
// this menu's trigger when it closes. TT-86d: `piece` (the task has a parent) leaves
// Repeating out: a subtask comes back with its parent's copy (the server refuses it).
export const StatusMenu = {
  name: 'StatusMenu',
  components: { Tick },
  mixins: [placed, returnsFocus],
  props: { current: { type: String, default: '' }, piece: { type: Boolean, default: false } },
  emits: ['pick'],
  setup() {
    return { t, statusKind, statusColor, statusTitle, on };
  },
  computed: {
    names() {
      const names = statusList().map((status) => status.name);
      return this.piece ? names.filter((name) => name !== REPEATING) : names;
    },
  },
  mounted() {
    const options = [...this.$el.querySelectorAll('.tt-opt')];
    const current = options[this.names.indexOf(this.current)] || options[0];
    if (current) current.focus({ preventScroll: true });
  },
  methods: {
    onKey(event) {
      if (event.key === 'Escape') {
        event.preventDefault();
        event.stopPropagation();
        store.menu = null;
        return;
      }
      stepFocus(event, [...this.$el.querySelectorAll('.tt-opt, .tt-status-new')]);
    },
    openNew() {
      openStatusesDialog(this.trigger);
    },
  },
  template: `<div class="tt-pop tt-pop-status" role="listbox" :data-align="align" :data-side="side" :data-shift="on(shift)" :style="popStyle" @click.stop @mousedown.stop @keydown="onKey"><div v-for="s in names" :key="s" class="tt-opt" role="option" tabindex="0" :aria-selected="s === current" :data-selected="on(s === current)" @click="$emit('pick', s)" @keydown.enter.prevent="$emit('pick', s)" @keydown.space.prevent="$emit('pick', s)"><span class="tt-status-block" :data-status="statusKind(s)" :data-color="statusColor(s)" :title="statusTitle(s)"><span class="tt-status-name">{{ t('status.' + s) }}</span></span><Tick v-if="s === current"/></div><div class="tt-status-new" role="option" tabindex="0" aria-selected="false" aria-haspopup="dialog" @click="openNew" @keydown.enter.prevent="openNew" @keydown.space.prevent="openNew"><span class="tt-status-new-mark" aria-hidden="true">+</span>{{ t('statuses.new') }}</div></div>`,
};

// TT-33 (F7): a filter field on top takes the focus ("Find a person"; first
// name, surname, @username, case-insensitive: format.js `peopleMatch`); Down
// from it goes to the first match, Enter in it toggles that match; the options
// move with Up / Down (wrap), Home / End, Enter or Space toggles, Escape
// closes; typing on an option goes on in the field. TT-60: a teammate who has
// not opened the bot yet (`state: "pending"`, GET /api/users) is offered like
// anyone, with a muted hint under the name.
export const PeopleMenu = {
  name: 'PeopleMenu',
  components: { Disc, Tick },
  mixins: [placed, returnsFocus],
  // TT-93: `board`, the slug of the task's board: a private one offers its people only.
  props: { selected: { type: Array, default: () => [] }, board: { type: String, default: '' } },
  emits: ['toggle'],
  setup() {
    return { t, store, on, personName };
  },
  data() {
    return { query: '' };
  },
  computed: {
    people() {
      return boardPeople(store.users, boardOf(this.board)).filter((user) => peopleMatch(user, this.query, personName(user)));
    },
  },
  mounted() {
    if (this.$refs.find) this.$refs.find.focus({ preventScroll: true });
  },
  methods: {
    options() {
      return [...this.$el.querySelectorAll('.tt-opt')];
    },
    close(event) {
      event.preventDefault();
      event.stopPropagation();
      store.menu = null;
    },
    onFindKey(event) {
      if (event.key === 'Escape') {
        this.close(event);
      } else if (event.key === 'ArrowDown') {
        event.preventDefault();
        const first = this.options()[0];
        if (first) first.focus();
      } else if (event.key === 'Enter') {
        event.preventDefault();
        if (this.people.length) this.$emit('toggle', this.people[0].id);
      }
    },
    onOptionKey(event) {
      if (event.key === 'Escape') {
        this.close(event);
        return;
      }
      if (stepFocus(event, this.options())) return;
      // A letter typed on an option goes on in the field (the key lands there).
      if (event.key.length === 1 && !event.ctrlKey && !event.metaKey && !event.altKey && event.key !== ' ' && this.$refs.find) this.$refs.find.focus();
    },
  },
  template: `<div class="tt-pop tt-pop-people" role="listbox" aria-multiselectable="true" :data-align="align" :data-side="side" :data-shift="on(shift)" :style="popStyle" @click.stop @mousedown.stop><input ref="find" v-model="query" class="tt-pop-find" type="text" autocomplete="off" spellcheck="false" :placeholder="t('people.find')" :aria-label="t('people.find')" @keydown="onFindKey"><div v-for="u in people" :key="u.id" class="tt-opt" role="option" tabindex="0" :aria-selected="selected.includes(u.id)" :data-selected="on(selected.includes(u.id))" @click="$emit('toggle', u.id)" @keydown.enter.prevent="$emit('toggle', u.id)" @keydown.space.prevent="$emit('toggle', u.id)" @keydown="onOptionKey" :data-pending="on(u.state === 'pending')" :title="u.state === 'pending' ? t('people.pending') : null"><Disc :person="u"/><span class="tt-opt-name">{{ personName(u) }}<span v-if="u.state === 'pending'" class="tt-opt-hint">{{ t('people.pending') }}</span></span><Tick v-if="selected.includes(u.id)"/></div></div>`,
};

// The label list (TT-28, UX round 1 F19; Asana's typeahead): the same
// popover as the people menu, listing the labels this board has seen,
// filtered by what is typed; the highlighted one is taken with Enter. The
// options never take the focus (mousedown is prevented), so the input keeps
// it and its blur closes the list.
export const LabelMenu = {
  name: 'LabelMenu',
  mixins: [placed],
  props: { options: { type: Array, default: () => [] }, active: { type: Number, default: 0 } },
  emits: ['pick'],
  setup() {
    return { on };
  },
  template: `<div class="tt-pop tt-pop-labels" role="listbox" :data-align="align" :data-side="side" :data-shift="on(shift)" :style="popStyle" @click.stop @mousedown.prevent.stop><div v-for="(label, i) in options" :key="label" class="tt-opt" role="option" :aria-selected="i === active" :data-selected="on(i === active)" @click="$emit('pick', label)"><span class="tt-opt-name">{{ label }}</span></div></div>`,
};

// The labels that match what is typed: every label seen on the board for an
// empty field, else those starting with the text (case-insensitive).
export function labelMatches(text) {
  const q = String(text || '').trim().toLocaleLowerCase();
  if (!q) return store.labelsSeen.slice();
  return store.labelsSeen.filter((label) => label.toLocaleLowerCase().startsWith(q));
}

// The label input's behaviour, shared by the create row (desktop and phone),
// the nested add row and the drawer's editor: `labelKey` names its menu,
// `labelValue` / `setLabel` read and write the field, `onLabelEnter` and
// `onLabelEscape` are what Enter and Escape do when the list is not taking
// them. A typed prefix highlights its first match (Enter takes it); an empty
// field lists every label with nothing highlighted, so Enter there still
// does what it did (creates the task, saves the field). ArrowDown / ArrowUp
// move the highlight; Tab and blur close the list.
const labelTyping = {
  data() {
    return { labelIndex: -1 };
  },
  computed: {
    labelOpen() {
      return menuOpen('label', this.labelKey);
    },
    labelList() {
      return labelMatches(this.labelValue);
    },
  },
  methods: {
    openLabels() {
      this.labelIndex = String(this.labelValue || '').trim() ? 0 : -1;
      if (this.labelList.length) store.menu = { kind: 'label', key: this.labelKey };
      else if (this.labelOpen) store.menu = null;
    },
    closeLabels() {
      if (this.labelOpen) store.menu = null;
    },
    pickLabel(label) {
      this.setLabel(label);
      this.closeLabels();
    },
    onLabelKey(event) {
      const open = this.labelOpen && this.labelList.length > 0;
      if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
        if (!open) {
          this.openLabels();
          return;
        }
        event.preventDefault();
        const n = this.labelList.length;
        if (event.key === 'ArrowDown') this.labelIndex = (this.labelIndex + 1) % n;
        else this.labelIndex = this.labelIndex <= 0 ? n - 1 : this.labelIndex - 1;
      } else if (event.key === 'Enter') {
        event.preventDefault();
        if (open && this.labelIndex >= 0) this.pickLabel(this.labelList[Math.min(this.labelIndex, this.labelList.length - 1)]);
        else this.onLabelEnter(event);
      } else if (event.key === 'Escape') {
        if (open) {
          event.preventDefault();
          event.stopPropagation();
          this.closeLabels();
        } else {
          this.onLabelEscape(event);
        }
      } else if (event.key === 'Tab') {
        this.closeLabels();
      }
    },
  },
};

// The date picker (TT-23): our own calendar popover instead of the browser's
// (a white system sheet on the dark page). A month grid, Monday first, month
// and weekday names from the dictionaries, Today / Clear and a typed
// DD.MM.YYYY field; arrows move the day (PageUp / PageDown the month), Enter
// picks, Escape closes. It emits 'pick' with an ISO date or '' (clear) and
// 'close'; the parent owns the menu state (store.menu) and returns the focus
// to its trigger. The look follows the C-level dashboard's dark calendar.
// TT-69 (UX round 3, F4d: the grid took the focus and typed digits went
// nowhere): it opens with the focus in the DD.MM.YYYY field, its text
// selected, so typing replaces it and Enter saves; ArrowDown from the field
// enters the grid on the chosen day (today when there is none). A touch
// screen (`pointer: coarse`) keeps the focus on the grid's day, as before: a
// focused field there would raise the phone's keyboard over the calendar.
export const DateMenu = {
  name: 'DateMenu',
  mixins: [placed],
  props: { value: { type: String, default: '' } },
  emits: ['pick', 'close'],
  setup() {
    return { t, on, formatDateFull };
  },
  data() {
    const today = todayIso();
    return {
      active: partsOf(this.value) ? this.value : today,
      today,
      text: formatDateFull(this.value),
      invalid: false,
    };
  },
  computed: {
    view() {
      return partsOf(this.active);
    },
    weeks() {
      return monthGrid(this.view.year, this.view.month);
    },
    title() {
      return `${t(`cal.month.${this.view.month}`)} ${this.view.year}`;
    },
    weekdays() {
      return [1, 2, 3, 4, 5, 6, 7].map((n) => t(`cal.wd.${n}`));
    },
  },
  mounted() {
    if (window.matchMedia && window.matchMedia('(pointer: coarse)').matches) this.focusActive();
    else this.focusField();
  },
  methods: {
    focusField() {
      this.$nextTick(() => {
        const input = this.$refs.input;
        if (!input) return;
        input.focus({ preventScroll: true });
        input.select();
      });
    },
    focusActive() {
      this.$nextTick(() => {
        const day = this.$el.querySelector('.tt-cal-day[tabindex="0"]');
        if (day) day.focus();
      });
    },
    move(iso) {
      this.active = iso;
      this.focusActive();
    },
    shiftMonth(n) {
      this.active = addMonths(this.active, n);
    },
    onDayKey(event) {
      const steps = { ArrowLeft: -1, ArrowRight: 1, ArrowUp: -7, ArrowDown: 7 };
      if (event.key in steps) {
        event.preventDefault();
        this.move(addDays(this.active, steps[event.key]));
      } else if (event.key === 'PageUp' || event.key === 'PageDown') {
        event.preventDefault();
        this.move(addMonths(this.active, event.key === 'PageUp' ? -1 : 1));
      } else if (event.key === 'Enter' || event.key === ' ') {
        event.preventDefault();
        this.pick(this.active);
      }
    },
    onTyping(event) {
      this.invalid = false;
      const iso = parseDateInput(event.target.value);
      if (iso) this.active = iso;
    },
    typed() {
      const iso = parseDateInput(this.text);
      if (iso === null) this.invalid = true;
      else this.pick(iso);
    },
    pick(iso) {
      this.$emit('pick', iso);
    },
  },
  template: `
<div class="tt-pop tt-cal" role="dialog" :aria-label="t('panel.pickDate')" :data-align="align" :data-side="side" :data-shift="on(shift)" :style="popStyle" @click.stop @mousedown.stop @keydown.esc.stop.prevent="$emit('close')">
  <div class="tt-cal-head">
    <button class="tt-cal-nav" type="button" :aria-label="t('cal.prev')" @click="shiftMonth(-1)">‹</button>
    <span class="tt-cal-title" aria-live="polite">{{ title }}</span>
    <button class="tt-cal-nav" type="button" :aria-label="t('cal.next')" @click="shiftMonth(1)">›</button>
  </div>
  <div class="tt-cal-grid" role="grid" :aria-label="title">
    <div class="tt-cal-row" role="row"><span v-for="(w, i) in weekdays" :key="i" class="tt-cal-wd" role="columnheader">{{ w }}</span></div>
    <div v-for="(week, i) in weeks" :key="i" class="tt-cal-row" role="row">
      <span v-for="d in week" :key="d.iso" class="tt-cal-cell" role="gridcell" :aria-selected="d.iso === value ? 'true' : 'false'"><button type="button" class="tt-cal-day" :tabindex="d.iso === active ? 0 : -1" :data-iso="d.iso" :data-outside="on(!d.inMonth)" :data-today="on(d.iso === today)" :data-selected="on(d.iso === value)" :aria-label="formatDateFull(d.iso)" :aria-current="d.iso === today ? 'date' : null" @click="pick(d.iso)" @keydown="onDayKey">{{ d.day }}</button></span>
    </div>
  </div>
  <div class="tt-cal-foot">
    <input ref="input" class="tt-cal-input" type="text" inputmode="numeric" v-model="text" maxlength="10" :placeholder="t('cal.format')" :aria-label="t('cal.typeDate')" :aria-invalid="invalid ? 'true' : null" @input="onTyping" @keydown.enter.prevent="typed" @keydown.down.prevent="focusActive">
    <button class="tt-btn-text" type="button" data-primary @click="pick(today)">{{ t('cal.today') }}</button>
    <button class="tt-btn-text" type="button" @click="pick('')">{{ t('cal.clear') }}</button>
  </div>
</div>`,
};

export { labelTyping };
