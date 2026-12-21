// The team's load on a board that shows it (TT-57, TT-64): `GET /api/load` for a week, read
// when the view is the board that shows it (views.js `showsLoad`) and again with
// each read of that view's list (store/poll.js `loadTasks`: the poll, the re-read
// after a write), the chip's popover and the week's calendar. The popover is the
// page's one open menu (`store.menu`, kind `load`, key the person's id), so Escape,
// a click outside and the poll's hold treat it as every other popover; while it is
// open a newer answer waits and lands when it closes, so the list under the pointer
// holds. The calendar is a menu too (kind `week`); nothing waits for it.
//
// TT-64: the week is a lens (TT-36's rule): the current week unless the person
// moved (the arrows, the calendar), never stored, so a reload, the next visit and
// a board and back all start on the current week; the two tabs keep it. The
// current week is asked with no period at all, so the server's Kyiv day decides
// it (and a page left open over Sunday night moves on by itself at the next poll).
import { api, query } from '../api.js';
import { addDays, mondayOf } from '../calendar.js';
import { showsLoad } from '../views.js';
import { store } from './state.js';

const { reactive } = window.Vue;

export const load = reactive({
  ready: false, // an answer has arrived (the row shows nothing before it: no flash of zeros)
  today: '', // the team's day of the answer (Kyiv), what the popover's late marks compare with
  from: '', // the answer's week: its Monday and its Sunday (YYYY-MM-DD)
  to: '',
  week: '', // the week chosen by the arrows or the calendar (its Monday); '' = the current week
  waiting: false, // a read of another week is on its way (the chips still show the last one)
  people: [], // the answer's people, the busiest first
  anchor: null, // the open chip's box in window px ({ left, right, top, bottom }), where the popover goes
});

let seq = 0;
let held = null; // an answer that came while the popover was open: { data, week }
let visited = null; // the board of the last read: entering the load board anew starts on the current week

export function loadMenuOpen() {
  return Boolean(store.menu && store.menu.kind === 'load');
}

function apply(data) {
  load.today = typeof data.today === 'string' ? data.today : '';
  load.from = typeof data.from === 'string' ? data.from : '';
  load.to = typeof data.to === 'string' ? data.to : '';
  load.people = Array.isArray(data.people) ? data.people : [];
  load.waiting = false;
  load.ready = true;
}

// The Monday of the week on the screen: the chosen one, else the answer's.
export function shownMonday() {
  return load.week || load.from || mondayOf(load.today);
}

// The path of a week's read: the current week asks for no period (the server's).
export function loadPath(week) {
  return week ? `/api/load${query({ from: week, to: addDays(week, 6) })}` : '/api/load';
}

// A read of the load, when the view shows it. A failure leaves the row as it
// was; an answer that raced a newer read, a view switch or another week is dropped.
export async function refreshLoad() {
  const board = store.board;
  if (board !== visited) {
    visited = board;
    // a new visit of the board: the current week (the lens); another week's answer is not shown meanwhile
    load.week = '';
    if (load.from && load.from !== mondayOf(load.today)) load.ready = false;
  }
  if (!showsLoad(board, store.boards) || store.auth !== 'in') return;
  seq += 1;
  const mine = seq;
  const week = load.week;
  let data;
  try {
    data = await api('GET', loadPath(week));
  } catch {
    if (mine === seq) load.waiting = false;
    return; // the list's own read of the same cycle says it (a toast, the stale note, a sign-out)
  }
  if (mine !== seq || store.board !== board || load.week !== week) return;
  if (loadMenuOpen()) {
    held = { data, week };
    return;
  }
  held = null;
  apply(data);
}

// The popover closed: the answer that waited lands now, if it is still the week shown.
export function releaseLoad() {
  if (!held || loadMenuOpen()) return;
  const { data, week } = held;
  held = null;
  if (week === load.week) apply(data);
}

// The week to show, by any day of it (the arrows, the calendar, "This week"): the
// current week is '' again, so its reads follow the server's day.
export function chooseWeek(day) {
  const monday = mondayOf(day);
  if (!monday) return;
  const current = mondayOf(load.today);
  const week = monday === current ? '' : monday;
  if (week === load.week && (week || load.from === current)) return;
  if (loadMenuOpen()) store.menu = null;
  held = null;
  load.week = week;
  load.waiting = true;
  refreshLoad();
}

// An arrow: the week before (-1) or after (1) the one on the screen.
export function stepWeek(n) {
  const monday = shownMonday();
  if (monday) chooseWeek(addDays(monday, 7 * n));
}

// A chip's click: its popover opens under it (another person's closes), or closes.
export function toggleLoad(id, anchor) {
  if (store.menu && store.menu.kind === 'load' && store.menu.key === id) {
    store.menu = null;
    return;
  }
  load.anchor = anchor;
  store.menu = { kind: 'load', key: id };
}

// Escape, Tab: the popover closes and the chip takes the focus back.
export function closeLoad({ focus = false } = {}) {
  const open = loadMenuOpen() ? store.menu.key : null;
  if (open === null) return;
  store.menu = null;
  if (!focus) return;
  window.setTimeout(() => {
    const chip = document.querySelector(`.tt-load-chip[data-person="${open}"]`);
    if (chip) chip.focus({ preventScroll: true });
  }, 0);
}
