// The popovers' shared rules: the open menu, the placement, the focus that goes
// back to the trigger, the arrow keys of the options (TT-48: part of components.js).
import { stepIndex } from '../format.js';
import { lengthPx } from '../prefs.js';
import { store } from '../store.js';

const on = (flag) => (flag ? '' : null); // a boolean data-* attribute

export function toggleMenu(kind, key) {
  const open = store.menu && store.menu.kind === kind && store.menu.key === key;
  store.menu = open ? null : { kind, key };
}

export function menuOpen(kind, key) {
  return Boolean(store.menu && store.menu.kind === kind && store.menu.key === key);
}

// Where a popover opens (TT-25, one rule for the status, people, label menus
// and the date picker): it hugs its anchor's right edge when it would leave
// the window on the right, and opens above the anchor when it would leave the
// window at the bottom and there is room above (under the top bar). The
// anchor is the popover's positioned parent. TT-28 (UX round 1, F2: the
// phone sheet's calendar opened 208 px off the left edge): when neither
// alignment keeps the popover inside [gutter, clientWidth - gutter], it stays
// start-aligned and is pinned inside with a translate (`shift`, px). Returns
// the data-* values the stylesheet keys on. TT-31: the tokens are rem now
// (the text size), read in px through the root's font size; the gear's menu
// in the header (above the drawer) is placed like the others.
export function placePopover(el) {
  const box = el.getBoundingClientRect();
  const anchor = el.parentElement.getBoundingClientRect();
  const root = window.getComputedStyle(document.documentElement);
  const rootPx = parseFloat(root.fontSize) || 16;
  const bar = lengthPx(root.getPropertyValue('--topbar-h'), rootPx);
  const gutter = lengthPx(root.getPropertyValue('--gutter-compact'), rootPx);
  let maxRight = document.documentElement.clientWidth - gutter;
  let minLeft = gutter;
  // Beside the open drawer (TT-28, F12) the table's popovers must not slide under it.
  const drawer = document.querySelector('.tt-drawer');
  if (drawer && !drawer.contains(el) && !el.closest('.tt-topbar')) maxRight = Math.min(maxRight, drawer.getBoundingClientRect().left - gutter);
  // TT-47: and the drawer's own popovers stay inside it (it clips what leaves its left edge): it keeps
  // its 480 px at every text step while a popover grows with its text (the date picker at Larger)
  if (drawer && drawer.contains(el)) minLeft = drawer.getBoundingClientRect().left + gutter;
  // TT-34: a sheet that scrolls sideways clips what leaves it, so its box bounds the popover too.
  const sheet = el.closest('.tt-sheet[data-scroll]');
  let floor = window.innerHeight;
  let ceiling = bar;
  if (sheet) {
    const room = sheet.getBoundingClientRect();
    floor = Math.min(floor, room.bottom);
    ceiling = Math.max(ceiling, room.top);
    maxRight = Math.min(maxRight, room.right);
    minLeft = Math.max(minLeft, room.left);
  }
  const side = box.bottom > floor && anchor.top - box.height > ceiling ? 'top' : null;
  let align = null;
  let shift = 0;
  if (box.right > maxRight) {
    const endLeft = anchor.right - box.width;
    if (endLeft >= minLeft) align = 'end';
    else {
      // TT-66: rounded toward the inside, so a popover of a fractional width pinned to the right
      // bound never ends a fraction of a pixel past it (the phone sheet's calendar from the
      // compact grid's Deadline ended at 374.3 in a 374 px room).
      const target = Math.max(minLeft, maxRight - box.width);
      shift = target === minLeft ? Math.ceil(target - box.left) : Math.floor(target - box.left);
    }
  }
  return { align, side, shift };
}

// TT-34: the room a menu placed at a point may use, in window px (the rules
// above): inside the window's compact gutters, left of an open drawer, under
// the top bar.
function popLimits(el) {
  const root = window.getComputedStyle(document.documentElement);
  const rootPx = parseFloat(root.fontSize) || 16;
  const bar = lengthPx(root.getPropertyValue('--topbar-h'), rootPx);
  const gutter = lengthPx(root.getPropertyValue('--gutter-compact'), rootPx);
  let right = document.documentElement.clientWidth - gutter;
  const drawer = document.querySelector('.tt-drawer');
  if (drawer && !drawer.contains(el)) right = Math.min(right, drawer.getBoundingClientRect().left - gutter);
  return { left: gutter, right, top: bar, bottom: window.innerHeight - gutter };
}

function rectOf(el) {
  const r = el.getBoundingClientRect();
  return { left: r.left, right: r.right, top: r.top, bottom: r.bottom };
}

// The shared bits of a popover component: its placement state, set once it is
// in the DOM (mounted) and readable as data-align / data-side on its root, the
// pin as an inline --pop-shift.
// TT-33 (UX round 2, F7): every popover gives the focus back to what opened
// it when it closes (a pick, Escape, a click outside), never to the page's
// BODY: its trigger is the focused element inside the anchor when it opened
// (else the anchor's `aria-haspopup` control); once it is gone, the trigger
// takes the focus back unless something else took it (a click into a field).
function popTrigger(el) {
  const anchor = el.parentElement;
  const active = document.activeElement;
  if (anchor && active && active !== document.body && anchor.contains(active) && !el.contains(active)) return active;
  return anchor ? anchor.querySelector('[aria-haspopup]') : null;
}

const placed = {
  data() {
    return { align: null, side: null, shift: 0 };
  },
  computed: {
    popStyle() {
      return this.shift ? { '--pop-shift': `${this.shift}px` } : null;
    },
  },
  mounted() {
    Object.assign(this, placePopover(this.$el));
  },
};

// The status and people menus (not the label list, whose field keeps the
// focus, nor the date picker, which hands it back itself).
const returnsFocus = {
  mounted() {
    this.trigger = popTrigger(this.$el);
  },
  beforeUnmount() {
    const trigger = this.trigger;
    if (!trigger) return;
    window.setTimeout(() => {
      const active = document.activeElement;
      if ((!active || active === document.body || !active.isConnected) && trigger.isConnected) trigger.focus({ preventScroll: true });
    }, 0);
  },
};

// The arrow keys of a menu's options (TT-33, F7): Down / Up with wrap,
// Home / End; `items` are the option elements in order.
function stepFocus(event, items) {
  const next = stepIndex(items.length, items.indexOf(document.activeElement), event.key);
  if (next === null) return false;
  event.preventDefault();
  items[next].focus();
  return true;
}

export { on, placed, popLimits, rectOf, returnsFocus, stepFocus };
