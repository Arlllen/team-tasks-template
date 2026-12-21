// The team's load on the load board (TT-57, TT-64): one row between the context line
// and the table. On the left the caption, the week's picker: "‹ 22-28.09 ›", a
// click on the dates opens a small month calendar (WeekMenu), "This week" when away
// from it. Then a chip per person with something due in the week, then the people
// with nothing as muted names. TT-70 (owner: "stack the info"): a chip is two lines
// beside its disc, the name and the fraction done of the week's total "3/7" on the
// first, "2 late · +5 earlier" (the late ones, and on the current week the debt) in
// the small size and the overdue colour on the second; a chip with neither is one
// line, and once any chip has two every chip takes the two-line height
// (`data-stacked` on the row). On the desktop the chips wrap onto more rows under
// the caption; on the phone the row is one line that scrolls sideways (the fade, the
// wheel: the scroll bookkeeping below, idle where the strip does not scroll). A chip
// opens a popover with the person's week: TT-70's "In work" first on every week (their
// tasks in Working on it whatever the deadline, each with its board), then the debt on
// the current week, the week's tasks by board, the undated ones last (a task in work
// there carries the small status pill); a task there opens in the drawer over this
// board. The data, the chosen week (a lens) and the popover's open state
// live in store/load.js; the phone's strip scrolls, so the popover is placed at a
// point (the row menu's way, TT-34), outside the strip.
import { addDays, addMonths, monthGrid, mondayOf, partsOf } from '../calendar.js';
import { formatDate, formatDateFull, statusKey } from '../format.js';
import { isClosed } from '../statuses.js';
import { translatePlural } from '../i18n.js';
import { placeMenu } from '../rowmenu.js';
import { chipStacks, isCurrentWeek, lateOn, loadChip, loadRow, loadSections, viewSearch, weekText } from '../views.js';
import { chooseWeek, closeLoad, load, openTask, personName, releaseLoad, shownMonday, stepWeek, store, t, toggleLoad } from '../store.js';
import { Disc } from './faces.js';
import { menuOpen, on, placed, popLimits, rectOf, stepFocus, toggleMenu } from './popover.js';

// The popover's distance from its chip, px (the menus' --sp-1).
const GAP = 4;
// The calendar is a menu of its own (store.menu): Escape and a click outside close it.
const WEEK_MENU = ['week', 'load'];

function chipOf(id) {
  return `.tt-load-chip[data-person="${id}"]`;
}

// The chip's numbers said in words: "3 of 7 done", "2 late", "+5 earlier" (the
// ones there are), for the chip's label and the popover's head.
function chipWords(chip) {
  const lang = store.lang;
  return [
    chip.total ? t('load.doneOf', { done: chip.done, total: chip.total }) : null,
    chip.late ? translatePlural(lang, 'load.late', chip.late) : null,
    chip.earlier ? t('load.earlier', { n: chip.earlier }) : null,
  ].filter(Boolean);
}

export const LoadMenu = {
  name: 'LoadMenu',
  props: {
    person: { type: Object, required: true },
    current: { type: Boolean, default: false }, // the current week: the debt comes first
    dates: { type: String, default: '' },
  },
  setup() {
    return { t, on, formatDate, statusKey };
  },
  data() {
    return { left: 0, top: 0, ready: false };
  },
  computed: {
    name() {
      return personName(this.person);
    },
    // "Anna · 3 of 7 done · 2 late · +5 earlier"
    head() {
      return [this.name, ...chipWords(loadChip(this.person, { current: this.current }))].join(' · ');
    },
    sections() {
      return loadSections(this.person, store.boards, { current: this.current });
    },
    style() {
      return { left: `${this.left}px`, top: `${this.top}px`, visibility: this.ready ? null : 'hidden' };
    },
  },
  mounted() {
    this.place();
    window.addEventListener('resize', this.onResize);
    this.$nextTick(() => {
      const first = this.$el.querySelector('.tt-load-task');
      if (first) first.focus({ preventScroll: true });
    });
  },
  beforeUnmount() {
    window.removeEventListener('resize', this.onResize);
  },
  methods: {
    place() {
      const el = this.$el;
      const origin = (el.offsetParent || document.body).getBoundingClientRect();
      const box = el.getBoundingClientRect();
      const chip = load.anchor || rectOf(document.querySelector(chipOf(this.person.id)) || el);
      const anchor = { ...chip, top: chip.top - GAP, bottom: chip.bottom + GAP };
      const at = placeMenu(anchor, { width: box.width, height: box.height }, popLimits(el));
      this.left = at.left - origin.left;
      this.top = at.top - origin.top;
      this.ready = true;
    },
    heading(section) {
      if (section.kind === 'working') return t('load.working');
      if (section.kind === 'earlier') return t('load.earlierGroup');
      if (section.kind === 'undated') return t('load.noDate');
      return section.name;
    },
    // the tick: a finished task (TT-38b: any status that closes it; the "In work" pill stays Working on it alone)
    done(task) {
      return isClosed(task.status);
    },
    // TT-70: a task in work carries the small status pill under its deadline (or in No
    // date), so it reads as the same task as the one in the "In work" group above
    pill(section, task) {
      return section.kind !== 'working' && statusKey(task.status) === 'working';
    },
    // the "In work" group spans the boards: each row names its board
    boardName(slug) {
      return ((store.boards || []).find((board) => board.slug === slug) || {}).name || slug;
    },
    late(task) {
      return !this.done(task) && lateOn(task.deadline, load.today);
    },
    href(task) {
      return `/${viewSearch({ board: store.board, tab: store.tab, task: task.id })}`;
    },
    onKey(event) {
      if (event.key === 'Escape' || event.key === 'Tab') {
        event.preventDefault();
        event.stopPropagation();
        closeLoad({ focus: true });
        return;
      }
      stepFocus(event, [...this.$el.querySelectorAll('.tt-load-task')]);
    },
    // The drawer opens over this board (a history step, as every open); a
    // modified click keeps the browser's own way (a new tab).
    pick(task, event) {
      if (event.ctrlKey || event.metaKey || event.shiftKey || event.button === 1) return;
      event.preventDefault();
      openTask(task.id, { from: chipOf(this.person.id) });
    },
    onResize() {
      closeLoad();
    },
  },
  template: `<div class="tt-pop tt-load-pop" role="dialog" :aria-label="t('load.tasksOf', { name, dates })" :data-for="person.id" :style="style" @keydown="onKey">
  <p class="tt-load-head">{{ head }}</p>
  <section v-for="section in sections" :key="section.key" class="tt-load-group" :data-kind="section.kind" :data-board="section.kind === 'board' ? section.key : null">
    <h3 class="tt-load-board">{{ heading(section) }}<span class="tt-load-count">{{ section.tasks.length }}</span></h3>
    <ul class="tt-load-tasks"><li v-for="task in section.tasks" :key="task.id"><a class="tt-opt tt-load-task" :href="href(task)" :data-id="task.id" :data-sub="on(task.parent_id !== null && task.parent_id !== undefined)" :data-done="on(done(task))" :title="task.title" @click="pick(task, $event)"><span v-if="done(task)" class="tt-load-tick" aria-hidden="true">✓</span><span class="tt-load-title">{{ task.title }}</span><span v-if="done(task)" class="tt-sr">{{ ' · ' + t('status.' + task.status) }}</span><span v-if="pill(section, task)" class="tt-status-block tt-load-status" :data-status="statusKey(task.status)">{{ t('status.' + task.status) }}</span><span v-if="section.kind === 'working'" class="tt-load-where">{{ boardName(task.board) }}</span><span v-if="task.deadline" class="tt-load-date" :data-late="on(late(task))">{{ formatDate(task.deadline) }}</span></a></li></ul>
  </section>
</div>`,
};

// The week's calendar (TT-64): a month grid, Monday first, the weeks as rows, the
// week on the screen marked, today ringed; a click on any day chooses its week. The
// keyboard: arrows move by day, PageUp / PageDown by month, Enter (or Space) chooses,
// Escape closes (the row gives the focus back to the dates). The date picker's look
// and grid (TT-23: calendar.js), placed by the popovers' shared rule (popover.js).
export const WeekMenu = {
  name: 'WeekMenu',
  mixins: [placed],
  props: {
    week: { type: String, required: true }, // the Monday of the week on the screen
    today: { type: String, default: '' },
  },
  emits: ['pick', 'close'],
  setup() {
    return { t, on, formatDateFull };
  },
  data() {
    // the focus starts on today in the current week, else on the week's Monday
    return { active: this.today && mondayOf(this.today) === this.week ? this.today : this.week };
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
    this.focusActive();
  },
  methods: {
    chosen(days) {
      return days[0].iso === this.week;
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
        this.$emit('pick', this.active);
      }
    },
  },
  template: `
<div class="tt-pop tt-cal tt-load-cal" role="dialog" :aria-label="t('load.calendar')" :data-align="align" :data-side="side" :data-shift="on(shift)" :style="popStyle" @click.stop @mousedown.stop @keydown.esc.stop.prevent="$emit('close')">
  <div class="tt-cal-head">
    <button class="tt-cal-nav" type="button" :aria-label="t('cal.prev')" @click="shiftMonth(-1)">‹</button>
    <span class="tt-cal-title" aria-live="polite">{{ title }}</span>
    <button class="tt-cal-nav" type="button" :aria-label="t('cal.next')" @click="shiftMonth(1)">›</button>
  </div>
  <div class="tt-cal-grid" role="grid" :aria-label="title">
    <div class="tt-cal-row" role="row"><span v-for="(w, i) in weekdays" :key="i" class="tt-cal-wd" role="columnheader">{{ w }}</span></div>
    <div v-for="days in weeks" :key="days[0].iso" class="tt-cal-row tt-load-week" role="row" :data-chosen="on(chosen(days))" :data-monday="days[0].iso">
      <span v-for="d in days" :key="d.iso" class="tt-cal-cell" role="gridcell" :aria-selected="chosen(days) ? 'true' : 'false'"><button type="button" class="tt-cal-day" :tabindex="d.iso === active ? 0 : -1" :data-iso="d.iso" :data-outside="on(!d.inMonth)" :data-today="on(d.iso === today)" :aria-label="formatDateFull(d.iso)" :aria-current="d.iso === today ? 'date' : null" @click="$emit('pick', d.iso)" @keydown="onDayKey">{{ d.day }}</button></span>
    </div>
  </div>
</div>`,
};

export const LoadRow = {
  name: 'LoadRow',
  components: { Disc, LoadMenu, WeekMenu },
  setup() {
    return { load, store, t, on, personName };
  },
  data() {
    return { edge: { before: false, after: false } }; // the strip hides chips before / after its box
  },
  computed: {
    // the answer's week is the current one: its chips carry the debt, its popovers start with it
    current() {
      return isCurrentWeek(load.from, load.today);
    },
    row() {
      return loadRow(load.people, { current: this.current });
    },
    chips() {
      const chips = {};
      for (const person of this.row.busy) chips[person.id] = loadChip(person, { current: this.current });
      return chips;
    },
    // TT-70: a chip with a second line makes every chip of the row two lines high
    stacked() {
      return this.row.busy.some((person) => chipStacks(this.chips[person.id]));
    },
    // the week on the screen (the chosen one at once, before its answer lands)
    monday() {
      return shownMonday();
    },
    dates() {
      return weekText(this.monday, this.monday ? addDays(this.monday, 6) : '', load.today);
    },
    away() {
      return load.week !== '';
    },
    open() {
      return store.menu && store.menu.kind === 'load' ? store.menu.key : null;
    },
    opened() {
      return this.row.busy.find((person) => person.id === this.open) || null;
    },
    calendarOpen() {
      return menuOpen(...WEEK_MENU);
    },
  },
  watch: {
    // The popover closed (a pick, Escape, a click outside): a newer answer that waited lands.
    open(now) {
      if (now === null) releaseLoad();
    },
  },
  mounted() {
    window.addEventListener('resize', this.measure);
    this.measure();
  },
  updated() {
    this.measure();
  },
  beforeUnmount() {
    window.removeEventListener('resize', this.measure);
  },
  methods: {
    // The strip's hidden ends fade out (data-before / data-after): one line that scrolls says so.
    // TT-70: only the phone's strip scrolls; the desktop's wraps, so both stay off there.
    measure() {
      const el = this.$refs.strip;
      if (!el) return;
      const before = el.scrollLeft > 1;
      const after = el.scrollLeft + el.clientWidth < el.scrollWidth - 1;
      if (before !== this.edge.before || after !== this.edge.after) this.edge = { before, after };
    },
    // A mouse wheel over a strip that scrolls moves it sideways; at its end the page scrolls on.
    onWheel(event) {
      const el = event.currentTarget;
      if (el.scrollWidth <= el.clientWidth || Math.abs(event.deltaX) >= Math.abs(event.deltaY)) return;
      const next = Math.max(0, Math.min(el.scrollWidth - el.clientWidth, el.scrollLeft + event.deltaY));
      if (next === el.scrollLeft) return;
      event.preventDefault();
      el.scrollLeft = next;
    },
    late(person) {
      return translatePlural(store.lang, 'load.late', this.chips[person.id].late);
    },
    stacks(person) {
      return chipStacks(this.chips[person.id]);
    },
    label(person) {
      return t('load.chip', { name: personName(person), what: chipWords(this.chips[person.id]).join(', ') });
    },
    toggle(person, event) {
      toggleLoad(person.id, rectOf(event.currentTarget));
    },
    step(n) {
      stepWeek(n);
    },
    thisWeek() {
      chooseWeek(load.today);
    },
    toggleCalendar() {
      toggleMenu(...WEEK_MENU);
    },
    // A day picked in the calendar: its week, the calendar closed, the focus on the dates.
    pickDay(iso) {
      chooseWeek(iso);
      this.closeCalendar(true);
    },
    closeCalendar(focus = false) {
      if (this.calendarOpen) store.menu = null;
      if (!focus) return;
      this.$nextTick(() => {
        const dates = this.$el.querySelector('.tt-load-dates');
        if (dates) dates.focus({ preventScroll: true });
      });
    },
    // The strip scrolls sideways (the phone): the chip leaves the popover behind, so it closes.
    onScroll() {
      this.measure();
      if (this.open !== null) closeLoad();
    },
  },
  template: `<section v-if="load.ready" class="tt-load" :aria-label="t('load.label')" :data-stacked="on(stacked)">
  <div class="tt-load-caption">
    <span class="tt-load-nav"><button type="button" class="tt-load-arrow" data-dir="prev" :aria-label="t('load.prevWeek')" :title="t('load.prevWeek')" @click="step(-1)"><svg class="tt-chevron" viewBox="0 0 10 10" aria-hidden="true"><path d="M6.5 2 3.5 5 6.5 8"/></svg></button><span class="tt-anchor tt-load-when" data-menu-anchor><button type="button" class="tt-load-dates" aria-haspopup="dialog" :aria-expanded="calendarOpen ? 'true' : 'false'" :aria-label="t('load.pickWeek', { dates })" :title="t('load.calendar')" @click="toggleCalendar">{{ dates }}</button><WeekMenu v-if="calendarOpen" :week="monday" :today="load.today" @pick="pickDay" @close="closeCalendar(true)"/></span><button type="button" class="tt-load-arrow" data-dir="next" :aria-label="t('load.nextWeek')" :title="t('load.nextWeek')" @click="step(1)"><svg class="tt-chevron" viewBox="0 0 10 10" aria-hidden="true"><path d="M3.5 2 6.5 5 3.5 8"/></svg></button></span>
    <a v-if="away" class="tt-action tt-load-now" href="/" role="button" @click.prevent="thisWeek" @keydown.space.prevent="thisWeek">{{ t('load.thisWeek') }}</a>
  </div>
  <div ref="strip" class="tt-load-strip" :data-waiting="on(load.waiting)" :data-before="on(edge.before)" :data-after="on(edge.after)" @scroll.passive="onScroll" @wheel="onWheel">
    <button v-for="person in row.busy" :key="person.id" type="button" class="tt-load-chip" data-menu-anchor :data-person="person.id" :data-late="on(chips[person.id].late > 0)" aria-haspopup="dialog" :aria-expanded="open === person.id ? 'true' : 'false'" :aria-label="label(person)" @click="toggle(person, $event)"><Disc :person="person"/><span class="tt-load-lines"><span class="tt-load-main"><span class="tt-load-name">{{ personName(person) }}</span><span v-if="chips[person.id].total" class="tt-load-n"><span class="tt-load-done">{{ chips[person.id].done }}</span><span class="tt-load-total">/{{ chips[person.id].total }}</span></span></span><span v-if="stacks(person)" class="tt-load-detail"><span v-if="chips[person.id].late" class="tt-load-late">{{ late(person) }}</span><span v-if="chips[person.id].late && chips[person.id].earlier" class="tt-load-dot" aria-hidden="true">·</span><span v-if="chips[person.id].earlier" class="tt-load-debt">{{ t('load.earlier', { n: chips[person.id].earlier }) }}</span></span></span></button>
    <span v-if="row.idle.length" class="tt-load-free"><span class="tt-load-free-label">{{ t('load.free') }}</span><span v-for="(person, i) in row.idle" :key="person.id" class="tt-load-idle" :data-person="person.id" :title="t('load.idle')">{{ personName(person) }}{{ i < row.idle.length - 1 ? ',' : '' }}</span></span>
  </div>
  <LoadMenu v-if="opened" :key="opened.id + '@' + load.from" :person="opened" :current="current" :dates="dates"/>
</section>`,
};
