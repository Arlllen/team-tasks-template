// The person's view preferences (TT-31), pure: no DOM, no Vue, so
// tests/js/prefs.test.mjs imports this file directly. Two of them, both
// remembered in this browser only (localStorage), never on the server:
// the text size (three steps of the type tokens only, TT-47: the layout
// keeps its pixels) and the task drawer's width (dragged by its left edge).

// ---------------------------------------------------------------- text size

// The steps and their text scale: app.css keys --text-scale on <html data-text>
// (1 / 1.125 / 1.25), which only the type tokens (--fs-*) multiply. TT-47 (the
// owner's veto on TT-31, which scaled the root like browser zoom): the root is
// a fixed 16 px at every step, so the layout bounds, the gutters, the drawer's
// widths and the reflow rule below are the same pixels at every step.
export const TEXT_STEPS = ['normal', 'large', 'larger'];
export const TEXT_SCALE = { normal: 1, large: 1.125, larger: 1.25 };
export const ROOT_PX = 16;
export const DEFAULT_TEXT = 'normal';

// The browser-wide key is what boot.js reads before the first paint (no
// flash of the Normal size); the per-person key wins once /api/me says who
// is signed in (a shared browser keeps each person's own size).
export const TEXT_KEY = 'tt.text';

export function textKey(userId = null) {
  return userId === null || userId === undefined ? TEXT_KEY : `${TEXT_KEY}.${userId}`;
}

export function isTextStep(value) {
  return TEXT_STEPS.includes(value);
}

export function textStep(value) {
  return isTextStep(value) ? value : DEFAULT_TEXT;
}

// The step to apply: the person's own when stored, else this browser's last
// choice, else Normal. `storage` is anything with getItem (localStorage).
export function readTextStep(storage, userId = null) {
  const get = (key) => {
    try {
      return storage.getItem(key);
    } catch {
      return null;
    }
  };
  if (userId !== null && userId !== undefined) {
    const own = get(textKey(userId));
    if (isTextStep(own)) return own;
  }
  return textStep(get(TEXT_KEY));
}

// A choice is stored twice: as the person's and as this browser's (the next
// first paint, before anybody is known).
export function writeTextStep(storage, userId, step) {
  const value = textStep(step);
  try {
    storage.setItem(TEXT_KEY, value);
    if (userId !== null && userId !== undefined) storage.setItem(textKey(userId), value);
  } catch {
    /* storage blocked: the size holds for this page only */
  }
  return value;
}

// A length token from tokens.css in px ("3.25rem" at the 16 px root is 52;
// "24px" is 24), for the code that measures against tokens (the popover
// placement, the page's gutter).
export function lengthPx(text, rootPx = ROOT_PX) {
  const match = /^\s*(-?[\d.]+)(px|rem)?\s*$/.exec(String(text || ''));
  if (!match) return 0;
  const value = Number(match[1]);
  return match[2] === 'rem' ? value * rootPx : value;
}

// ---------------------------------------------------------------- the layout bounds

// The window widths the dashboard's layout switches at, in px, the same at
// every text step (TT-47; TT-31 multiplied them by the text scale).
//   PHONE: the list view up to this width (store.js, TT-02 / TT-25);
//   NARROW: the Label / Board columns fold up to this width (TT-25), and
//     beside a reflowing drawer up to this TABLE width (TT-28);
//   REFLOW: the open drawer reflows the table from this width up (TT-28,
//     review MF1 / MF2: People and Deadline keep their whole width beside it).
export const PHONE_PX = 820;
export const NARROW_PX = 1080;
export const REFLOW_PX = 1280;

// TT-39: the Author column (144 px) folds with Label (NARROW_PX, and beside a
// reflowing drawer), and also while the table's slot is up to AUTHOR_PX wide
// (a window up to about 1200 px, the drawer closed), so the title column keeps
// its room there; from a 1280 window up with no drawer it is on the screen.
export const AUTHOR_PX = 1120;

export function authorShown({ narrow = false, slotWidth = 0 } = {}) {
  return !narrow && !(slotWidth > 0 && slotWidth <= AUTHOR_PX);
}

export function layoutFlags(width) {
  return {
    phone: width <= PHONE_PX,
    narrow: width <= NARROW_PX,
    wide: width >= REFLOW_PX,
  };
}

// ---------------------------------------------------------------- the drawer's width

// The default is the --drawer-w token (30rem: 480 px), the floor 360 px, the
// same at every text step (TT-47: the drawer keeps its width, its text wraps);
// the ceiling is 80 % of the window; the keyboard moves the edge 24 px a press.
export const DRAWER_PX = 480;
export const DRAWER_MIN_PX = 360;
export const DRAWER_MAX_SHARE = 0.8;
export const DRAWER_STEP_PX = 24;
export const DRAWER_KEY = 'tt.drawer';

export function drawerKey(userId) {
  return `${DRAWER_KEY}.${userId}`;
}

export function drawerBounds(viewport) {
  const min = DRAWER_MIN_PX;
  return {
    min,
    max: Math.max(min, Math.floor(viewport * DRAWER_MAX_SHARE)),
    def: DRAWER_PX,
  };
}

export function clampWidth(width, bounds) {
  return Math.min(bounds.max, Math.max(bounds.min, Math.round(width)));
}

// The width on the screen: the person's (clamped to this window), else the default.
export function drawerWidth(stored, viewport) {
  const bounds = drawerBounds(viewport);
  return stored === null || stored === undefined ? Math.min(bounds.def, bounds.max) : clampWidth(stored, bounds);
}

// A key on the drawer's edge: Left widens (the edge moves left), Right
// narrows, Home / End go to the floor / the ceiling; null for any other key.
export function keyWidth(key, width, bounds) {
  if (key === 'ArrowLeft') return clampWidth(width + DRAWER_STEP_PX, bounds);
  if (key === 'ArrowRight') return clampWidth(width - DRAWER_STEP_PX, bounds);
  if (key === 'Home') return bounds.min;
  if (key === 'End') return bounds.max;
  return null;
}

// A stored width: a positive whole number of px, else null (the default).
export function parseWidth(text) {
  if (typeof text !== 'string' || !/^\d{1,5}$/.test(text)) return null;
  const value = Number(text);
  return value > 0 ? value : null;
}

// The narrowest table a reflowing drawer may leave (px, at every text step):
// what the default drawer leaves it at TT-28's 1280 bound, between the
// page's 24 px gutters: 1280 - 24 - 480 - 24 = 752 (the title column keeps its
// ~231 px, People and Deadline their whole width).
export const GUTTER_PX = 24;
export const TABLE_MIN_PX = REFLOW_PX - GUTTER_PX - DRAWER_PX - GUTTER_PX;

// The table's width beside a reflowing drawer, from the board page's own
// geometry (store.js reads it off the page, so this follows tokens.css):
// `page.width` is the page's (= the frame's) width, `page.left` its left
// padding (--page-x: the gutter, or the padding that centres TT-40's 1400 px
// column; the open drawer does not move it), `page.gutter` the --gutter in px.
// The reflow's right padding is the drawer plus the gutter, never less than
// --page-x (app.css), so the table is the page less both paddings.
export function tableRoom(page, drawer) {
  return page.width - page.left - Math.max(page.left, drawer + page.gutter);
}

// Whether the open drawer reflows the table (the page makes room for it) or
// overlays it. TT-28: from a REFLOW_PX window up. TT-31: and only while the
// table beside it keeps TABLE_MIN_PX, so People and Deadline stay whole beside
// a wider drawer too (TT-47: at every text step the same flips; the two
// columns widen with their text, the title column gives the room); a drawer dragged wider than
// that overlays the table, as every drawer does below 1280. Since TT-40 the
// room is the content column's (the page less its real side paddings, 260 px
// each at 1920), not the window's: "window - drawer >= 800" let a 1120 px
// drawer reflow a 1920 page and left its table 476 px. Where the page's
// paddings are the 24 px gutter (a Normal window below 1440) this is that old
// rule exactly: window - 48 - drawer >= 752, i.e. window - drawer >= 800.
export function reflows(viewport, drawer, page) {
  return viewport >= REFLOW_PX && tableRoom(page, drawer) >= TABLE_MIN_PX;
}

// ---------------------------------------------------------------- TT-66: the drawer's own layout

// The owner, 2026-09-25 (#10 on prod): "too much information stacked vertically, I scroll before
// I reach the description". The drawer lays the task out by ITS OWN width (the person's, dragged,
// or the default, clamped to the window: drawerWidth above), so a drag of its edge and a resize of
// the window both move it across the bound:
//   'wide' from DRAWER_WIDE_PX up: two columns, the task (title, description, subtasks, comments)
//     on the left and its fields in a side column at the right;
//   'compact' below it and on the phone sheet: one column, the fields as a two-column grid and the
//     assignees as one wrapping row, the description right under them.
// The same px at every text step (TT-47: the drawer keeps its pixels, its text wraps).
export const DRAWER_WIDE_PX = 880;

export function drawerLayout(width, phone = false) {
  return !phone && width >= DRAWER_WIDE_PX ? 'wide' : 'compact';
}

// TT-72 (review MF1: the chip took the title's room, the placeholder was cut at 360 px): the drawer's
// "Add subtask" row names its one person beside the disc only while the title input keeps
// PIECE_INPUT_SHARE of the row and its placeholder whole with the name there. Pure, in px as the row
// is laid out now: `row` and `input` their widths, `frame` the input's paddings and borders, `name`
// the name's width with its gap, `shown` whether the name is on the row now (its room then already
// out of the input's), `need` the placeholder's width in the input's font.
export const PIECE_INPUT_SHARE = 0.6;

export function pieceNameFits({ row, input, frame, name, shown, need }) {
  const width = shown ? input : input - name;
  return row > 0 && width >= PIECE_INPUT_SHARE * row && width - frame >= need;
}

// The wide drawer's side column keeps its top in view while the task scrolls (sticky), but only
// while the whole column fits the drawer's height (`room`: the scroll box less its padding): a
// taller one (a long team on a short window) scrolls with the task, or its last fields would be
// out of reach until the very end of the scroll.
export function sideSticks(sideHeight, room) {
  return sideHeight > 0 && room > 0 && sideHeight <= room;
}

// ---------------------------------------------------------------- TT-34: the table's column widths

// The header's dividers drag the column to their left: Title, Status,
// Assignees, Author, Deadline, Label (the Board column of My tasks and the
// grip / toggle slot are fixed). Remembered per person and per board in this
// browser (`tt.cols.<user id>.<board>`, the sort's key family), only the
// widths the person set. TT-34b (Monday's rule): the dragged divider follows
// the pointer, the column to its left changes by the pointer's delta, every
// column to its right shifts, no other column changes width. With no width
// set the title column absorbs what the others leave (never less than its
// minimum: the table then grows and the sheet scrolls sideways); once a width
// is set the title is pinned too (`pin`: its width when the first change
// began, or the person's own `title`), the table is the sum of its columns
// and the room left in the sheet stays empty on the right.
export const COL_KEY = 'tt.cols';
export const COL_KEYS = ['title', 'status', 'people', 'author', 'date', 'label'];
export const PIN_KEY = 'pin'; // the title's pinned width while other widths are set (not the person's own)
export const COL_MIN = { title: 160, status: 120, people: 120, author: 100, date: 96, label: 80 };
export const COL_MAX_PX = 3000; // TT-34b: above a flexible title on a 2560 px screen, so pinning it never shrinks it
export const COL_STEP_PX = 8;

export function colsKey(userId, board) {
  return `${COL_KEY}.${userId}.${board}`;
}

export function clampCol(key, width) {
  return Math.min(COL_MAX_PX, Math.max(COL_MIN[key], Math.round(width)));
}

// The title's pin keeps its width as measured to the half pixel (a flexible
// title is often 574.5 px): pinning it moves nothing on the screen.
export function clampPin(width) {
  return Math.min(COL_MAX_PX, Math.max(COL_MIN.title, Math.round(width * 2) / 2));
}

// A stored text as the widths it holds (unknown keys and junk dropped, each
// clamped); {} for nothing or a broken text.
export function parseCols(text) {
  if (typeof text !== 'string' || !text) return {};
  let raw;
  try {
    raw = JSON.parse(text);
  } catch {
    return {};
  }
  const cols = {};
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return cols;
  for (const key of [...COL_KEYS, PIN_KEY]) {
    const value = raw[key];
    if (typeof value === 'number' && Number.isFinite(value) && value > 0) cols[key] = key === PIN_KEY ? clampPin(value) : clampCol(key, value);
  }
  return cols;
}

// The text stored for these widths; null (the key removed) when none is set.
export function colsToText(cols) {
  const kept = {};
  for (const key of [...COL_KEYS, PIN_KEY]) if (Number.isFinite(cols && cols[key])) kept[key] = cols[key];
  return Object.keys(kept).length ? JSON.stringify(kept) : null;
}

// A key on a focused divider: Left / Right move it by COL_STEP_PX, Home to the
// column's minimum, End to its usual width (null: the default); undefined for
// any other key. `width` is the column's width on the screen now.
export function keyCol(key, col, width) {
  if (key === 'ArrowLeft') return clampCol(col, width - COL_STEP_PX);
  if (key === 'ArrowRight') return clampCol(col, width + COL_STEP_PX);
  if (key === 'Home') return COL_MIN[col];
  if (key === 'End') return null;
  return undefined;
}

// The widths after `key` goes to `width` (null: its usual width), pure. The
// first width set pins the title at `titleNow` (its width on the screen as the
// change begins, so nothing moves); the last
// one gone unpins it (the title flexible again). The title's own reset drops
// the person's width and re-pins it at `titleNow` (the caller passes the
// width that fills the sheet) while other widths stay set.
export function withColWidth(cols, key, width, titleNow) {
  const next = { ...cols };
  if (width === null || width === undefined) {
    delete next[key];
    if (key === 'title') delete next[PIN_KEY];
  } else next[key] = clampCol(key, width);
  const set = COL_KEYS.some((k) => Number.isFinite(next[k]));
  if (!set) delete next[PIN_KEY];
  else if (!Number.isFinite(next.title) && !Number.isFinite(next[PIN_KEY]) && titleNow > 0) next[PIN_KEY] = clampPin(titleNow);
  return next;
}

// The title column's explicit width (px), or null while it is flexible.
export function titleWidth(cols) {
  if (!cols) return null;
  if (Number.isFinite(cols.title)) return cols.title;
  return Number.isFinite(cols[PIN_KEY]) ? cols[PIN_KEY] : null;
}

// The title's usual width beside set widths: what fills the sheet (the table
// `tableW` wide in a sheet `sheetW` wide), never under its minimum.
export function fillTitle(titleNow, tableW, sheetW) {
  return Math.max(COL_MIN.title, Math.floor(titleNow + sheetW - tableW));
}

// The narrowest the table may be: the title's minimum plus every other column
// as it stands (their px, the borders in: 1.5 px collapsed, counted as 1 so a
// title at its floor never tips the sheet into a 1 px scroll, review S2), so
// the title never drops below it.
export function tableMinWidth(othersPx) {
  return COL_MIN.title + othersPx + 1;
}

// ---------------------------------------------------------------- the API token's wait

// `Retry-After` (seconds) as the whole minutes the person is told to wait
// (at least one); null when the header is missing or not a number.
export function retryMinutes(seconds) {
  const value = Number(seconds);
  if (seconds === null || seconds === undefined || seconds === '' || !Number.isFinite(value) || value < 0) return null;
  return Math.max(1, Math.ceil(value / 60));
}

// The file name a Content-Disposition header gives (`attachment;
// filename="x.zip"` or the RFC 5987 `filename*=UTF-8''x.zip`), else null.
export function dispositionName(header) {
  const text = String(header || '');
  const star = /filename\*\s*=\s*(?:UTF-8|utf-8)''([^;]+)/.exec(text);
  if (star) {
    try {
      return decodeURIComponent(star[1].trim());
    } catch {
      /* a broken escape: try the plain parameter */
    }
  }
  const plain = /filename\s*=\s*"([^"]+)"|filename\s*=\s*([^;\s]+)/.exec(text);
  return plain ? (plain[1] || plain[2]).trim() : null;
}

// ---------------------------------------------------------------- TT-74: the gear's option rows

// The owner, 2026-09-26: "the options take a lot of vertical room ... one row: aa - Aa - AA, and
// a second row: Mine - All - Off". Each option group of the gear is one row: its head on the
// left, a segmented control of three cells on the right (settings.js OptionRow). A cell shows a
// short label; the full name stays in its aria-label and title.

// The text size's cells are a picture of each step: the same letters small, normal and large
// (the owner's sketch "аа - Аа - АА"), pinned like the avatar's initials, in every language.
export const TEXT_GLYPHS = { normal: 'aa', large: 'Aa', larger: 'AA' };

// Each row: its choices in order, the dictionary prefix of a cell's short label (none for the
// text size: its glyphs) and of the full name (the text steps' names; the mode in the bot's own
// words; "Where" as the bot says it).
export const GEAR_ROWS = {
  text: { values: TEXT_STEPS, short: null, long: 'text.' },
  mode: { values: ['mine', 'all', 'off'], short: 'notify.short.', long: 'notify.' },
  outlets: { values: ['telegram', 'teams', 'both'], short: 'outlet.short.', long: 'outlet.' },
};

// A row's cells in order, `{ value, short, long }`, through `translate` (a key to its text in the
// person's language).
export function gearChoices(row, translate) {
  const spec = GEAR_ROWS[row];
  if (!spec) return [];
  return spec.values.map((value) => ({
    value,
    short: spec.short ? translate(spec.short + value) : TEXT_GLYPHS[value],
    long: translate(spec.long + value),
  }));
}

// A key inside a row (the radio group's rule: the key moves the choice): Right / Down the next
// cell, Left / Up the previous one, both wrapping; Home / End the first / the last. The index
// the choice moves to among `n` cells from `index` (-1 = none chosen yet), or null for any other
// key (Enter and Space are the cell's own click, Tab leaves the row).
export function segmentStep(n, index, key) {
  if (!n) return null;
  if (key === 'ArrowRight' || key === 'ArrowDown') return index < 0 ? 0 : (index + 1) % n;
  if (key === 'ArrowLeft' || key === 'ArrowUp') return index <= 0 ? n - 1 : index - 1;
  if (key === 'Home') return 0;
  if (key === 'End') return n - 1;
  return null;
}

// The row's one Tab stop (the roving tabindex): the focused cell while the focus is in the row
// (a refused pick puts the choice back under it), else the chosen one, else the first.
export function segmentStop(values, current, focused = null) {
  if (Number.isInteger(focused) && focused >= 0 && focused < values.length) return focused;
  const at = values.indexOf(current);
  return at < 0 ? 0 : at;
}

// The menu kept under the pointer while the text size changes: the bar's text grows or shrinks
// and moves the gear the menu hugs, so the menu is shifted back to its right edge from before
// the change (`right`), never past the window's gutters (`min`, `max`). The px to add to its
// shift for a box now at `left` / `right`.
export function holdShift(box, right, min, max) {
  let delta = right - box.right;
  if (box.right + delta > max) delta = max - box.right;
  if (box.left + delta < min) delta = min - box.left;
  return Math.round(delta * 100) / 100;
}
