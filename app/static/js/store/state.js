// The dashboard's reactive state (`store`), the translator `t`, the localStorage
// keys and their guarded helpers, the constants the concerns share (TT-48: part
// of store.js, which re-exports it).
import { translate } from '../i18n.js';
import { DEFAULT_TEXT, REFLOW_PX } from '../prefs.js';
import { useStatusList } from '../statuses.js';
import { ASKED, MINE } from '../views.js';

const { reactive } = window.Vue;

export { ASKED, MINE };

const LS_LANG = 'tt.lang';
const LS_BOARD = 'tt.board';
const LS_INTENDED = 'tt.intended';
// TT-26: the header sort, per person and per board, a viewer convenience that
// lives in this browser only: `tt.sort.<user id>.<board>` = "deadline:asc".
const LS_SORT = 'tt.sort';
// TT-17: which parents are expanded, per person and per board, in this
// browser only: `tt.expanded.<user id>.<board>` = "12,15". TT-36: on My tasks,
// where a parent with a piece of mine opens by itself, the ones closed by hand
// too: `tt.collapsed.<user id>.@mine` = "10".
const LS_EXPANDED = 'tt.expanded';
const LS_COLLAPSED = 'tt.collapsed';
// A deep link opened without a session is restored after sign-in within the
// login link's lifetime (60 min).
const INTENDED_TTL_MS = 60 * 60 * 1000;
const POLL_MS = 30000;
// `?poll=<ms>` shortens the poll for the e2e smoke (1000..30000 ms, read once
// at start); the team never needs it.
const POLL_MIN_MS = 1000;
// A task that turned Done this recently counts as "just done" when it first
// shows up in the Done tab through the poll.
const RECENT_DONE_MS = 45000;

// TT-103: the instance's words, put into index.html's two metas by the server
// (app/dashboard.py render_index): the app's name (the bar, the tab) and the bot's
// @username (the sign-in button). Without a page (the node tests) the neutral ones.
function pageMeta(name) {
  if (typeof document === 'undefined') return '';
  const meta = document.querySelector(`meta[name="${name}"]`);
  return meta ? meta.getAttribute('content') || '' : '';
}
export const APP_NAME = pageMeta('tt-app') || 'Team Tasks';
export const BOT_USERNAME = pageMeta('tt-bot');
// No name known (BOT_USERNAME empty, getMe not answered): no link, the card says the bot is not connected.
export const BOT_LOGIN_URL = BOT_USERNAME ? `https://t.me/${BOT_USERNAME}?start=login` : '';
// How long a browser stays signed in, for the signed-out card's text: app/config.py
// SESSION_TTL_DAYS (tests/test_sign_in_copy.py keeps the two equal).
export const SESSION_DAYS = 30;
// The layout's window bounds live in prefs.js (TT-31 moved them there, pure;
// TT-47: the same px at every text step): PHONE_PX 820, the list view (state
// 12) up to it, the table does not fit a phone or a portrait tablet (story
// TT-02 says 480 px; see its dev report); NARROW_PX 1080, a narrow desktop
// (TT-25): the Label column folds away, and so does the Board column of My
// tasks (its picker moves into the title cell), so the title keeps at least
// 400 px on a half-width laptop window; TT-28 (UX round 1, F12): the same
// fold keys on the TABLE's width while the drawer is open and the page makes
// room for it (Asana's docked pane reflows the list), so the Deadline column
// stays visible next to an open task at 1440 and 1280. REFLOW_PX 1280: the
// drawer reflows the table only from this window width up (review of TT-28,
// MF1 / MF2): beside the drawer People and Deadline keep their full width (a
// narrower cell chops "13.09 прострочено" and "+1"), so the title column is
// what gives the room, and from 1280 up it keeps about 230 px (the width the
// reviewer's 1180 suggestion left it with the narrowed columns). Below, the
// drawer overlays the table as it did before TT-28 (at 900 a reflowed table
// had a 0 px title column). TT-31: a drawer dragged wider than the default
// reflows only while the table keeps the room the default drawer leaves it
// at 1280, 752 px (prefs.js `reflows`), measured on the page's own paddings
// since TT-40 centred the content (`measurePage`). The frame's `data-reflow` (app.js) is what
// the stylesheet keys the page's padding on, and `updateNarrow` below keys
// the fold on the same flag.
export { REFLOW_PX };
// How long a "saved" flash stays on a cell, a field or a comment (TT-28, F9):
// the CSS animation is --motion-saved (600 ms); the attribute leaves a little
// later and well inside a second of the change.
const SAVED_MS = 800;

function lsGet(key) {
  try {
    return window.localStorage.getItem(key);
  } catch {
    return null;
  }
}

function lsSet(key, value) {
  try {
    if (value === null || value === undefined) window.localStorage.removeItem(key);
    else window.localStorage.setItem(key, value);
  } catch {
    /* storage blocked: the choice just is not remembered */
  }
}

export const store = reactive({
  auth: 'loading', // 'loading' | 'in' | 'out' | 'error'
  botUrl: null, // TT-61: the login card's button when the address names a place (`start=login_<code>`), else BOT_LOGIN_URL
  me: null,
  microsoft: false, // TT-102: the signed-out card offers "Sign in with Microsoft" (GET /auth/options)
  lang: 'en',
  boards: [],
  statuses: [], // TT-38b: GET /api/statuses (the four and the team's own, in order), read with the boards (statuses.js reads it)
  statusesDialog: null, // TT-38b: the Statuses window is open: { seq } (store/statuses.js)
  boardsDialog: null, // TT-104: the admin's Boards window is open: { seq } (store/boards.js)
  teamDialog: null, // TT-107: the admin's Team page window: { seq, page, error } (store/team.js)
  viewers: null, // TT-93: the admin's "Who sees <board>" is open: { slug, seq } (components/viewers.js)
  users: [],
  labels: {}, // user id -> the name shown (first name, disambiguated)
  avatars: {}, // user id -> has_avatar from /api/users (TT-14); 'broken' once a photo failed to load
  board: MINE, // MINE = My tasks (every board), ASKED = I asked (TT-39), else a board slug (TT-25: no "All boards" view)
  tab: 'open', // 'open' | 'done'
  filters: { status: '', period: '', label: '', assignee: '', by: '', q: '' }, // assignee: a user id as text, '' = anyone (TT-28); by: '' = among the assignees, 'author' = asked by (TT-39); status may be 'overdue', period 'week' / 'last' (TT-33, F11)
  people: {}, // TT-39 (U3): user id -> a person on the lists who is not an active user (imported, `pending`)
  tasks: [], // the server's list for the current view
  viewKey: '',
  listReady: false,
  recent: [], // ids created in this view since it opened: they stay at the bottom, above the create row
  sort: null, // TT-26: the header sort of this board, { key, dir } or null (the manual order)
  drag: null, // TT-26: a row being dragged: { id, over, before, valid, mark: { key, edge } } (drag.js)
  announce: '', // TT-26: what the screen reader is told after a keyboard move (a polite live region)
  expanded: {}, // TT-17: parent id -> true when its subtasks are shown on this board
  collapsed: {}, // TT-36: parent id -> true when it was closed by hand on My tasks (where it may open by itself)
  subDrafts: {}, // TT-17: parent id -> the "Add subtask" row's draft { title, assignees, deadline, label, picked } (TT-72: `assignees` count once `picked`, before that the row's people are the pre-fill)
  pieceDrafts: {}, // TT-63 (R3): parent id -> the drawer's unsent "Add subtask" text (another parent's drawer never shows it; closing keeps it)
  piecePeople: {}, // TT-72: parent id -> the drawer's "Add subtask" people once picked { assignees, picked } (none: the pre-fill, store/writes.js `piecePeople`)
  parentDetail: null, // TT-17: the open subtask's parent, read only when the subtask has no creator of its own
  labelsSeen: [],
  selectedId: null,
  detail: null, // the open task: Task + comments + events + subtasks
  detailFailed: null, // TT-54: the open task's id when reading its details failed (its sections offer Retry)
  confirmDelete: false,
  deleteStale: null, // TT-63 (R2): { id, family: { subtasks, comments }, at, ready } after a 409 confirm_stale: the open dialog says what would go now, its Delete sends those numbers, and acts only from `at` + ASK_AGAIN_MS (`ready` then, review MF1)
  menuDelete: null, // review S3: the row menu's Delete { id, opened: the menu opened the drawer }, for Cancel
  nameDialog: null, // TT-52: the "Your name" dialog is open: { from: 'bar' | 'gear', seq } (store/me.js)
  menu: null, // { kind: 'status' | 'people' | 'lang', key }
  rowMenu: null, // TT-34: a row's context menu { id, anchor: { left, right, top, bottom } (window px), align: 'start' | 'end' }
  cols: {}, // TT-34: the view's column widths the person set (px by key: title, status, people, author, date, label; `pin` the title's pinned width, TT-34b; prefs.js)
  tableMin: 0, // TT-34: the table's min-width (px): the title's minimum plus the other columns
  sheetScrolls: false, // TT-34: the table is wider than its sheet, which then scrolls sideways
  colResizing: null, // TT-34: the column whose divider is being dragged
  adding: null, // TT-34: the parent whose "Add subtask" row the row menu opened (shown before its first piece too)
  jump: null, // TT-34: { id, to: 'comments' | 'piece' }: the drawer scrolls to the comments / focuses "Add subtask" once it shows that task
  toast: null, // { id, kind: 'error' | 'done' | 'created', text?, title?, undo?, taskId? }
  toastUndo: null, // a toast with Undo kept beside a newer one (store/toasts.js): two at most
  phone: false, // the window up to PHONE_PX: the list view
  narrow: false, // the table up to NARROW_PX (fewer columns), or narrower than NARROW_PX beside the open drawer
  windowNarrow: false, // the window itself up to NARROW_PX
  windowWide: false, // the window at REFLOW_PX or wider: an open drawer may reflow the table (else it overlays it)
  viewportW: 0, // TT-31: window.innerWidth, the width the bounds above compare with
  textStep: DEFAULT_TEXT, // TT-31: 'normal' | 'large' | 'larger' (the gear menu; <html data-text>; TT-47: the type tokens only, never the layout)
  drawerWidth: null, // TT-31: the person's drawer width in px (dragged or keyed), null = the default (--drawer-w)
  resizing: false, // TT-31: the drawer's edge is being dragged
  slotWidth: 0, // the content width the table has (a ResizeObserver on .surface-slot)
  page: { width: 0, left: 0, gutter: 0 }, // TT-31 x TT-40: the board page's width, left padding (--page-x) and --gutter in px, what the drawer's reflow rule measures the table's room with (measurePage)
  opener: null, // TT-28: what opened the drawer ({ id, phone }), so closing it returns the focus there
  celebrating: {}, // task id -> { seq, phase, snapshot, index }
  fly: null, // the loud celebration in flight: { seq, variant, still, sparks } (TT-25)
  // autoMine: the draft's assignees are the "me" that My tasks put there itself
  newTask: { board: '', title: '', assignees: [], deadline: '', label: '', autoMine: false },
  pending: 0,
  commentDrafts: {}, // task id -> the unsent comment (survives closing the drawer)
  trays: {}, // TT-20b: task id -> the comment box's files { items, notes, ask } (store/files.js; survives closing the drawer)
  fileAsks: {}, // TT-20b: task id -> a pasted picture over 5 MB waiting for the question { keys, names, sizes }
  uploading: {}, // TT-20b: task id -> how many task-level files are on their way
  lightbox: null, // TT-20b: the open task's picture shown large { index, back } (store/files.js)
  arrived: {}, // TT-33 (F3): task id -> true while a row that came from someone else flashes
  editDrafts: {}, // TT-33 (B2): "<task id>:<field>" -> a drawer text whose save failed, kept until it is saved or cancelled
  sync: { at: 0, failed: false, checked: 0 }, // TT-33 (B4): the last good list read, whether the last poll failed, when it was tried
});

// TT-38b: statuses.js asks the list through this getter, so a computed that asks whether a
// status closes follows the list.
useStatusList(() => store.statuses);

export function t(key, vars) {
  return translate(store.lang, key, vars);
}

export { INTENDED_TTL_MS, LS_BOARD, LS_COLLAPSED, LS_EXPANDED, LS_INTENDED, LS_LANG, LS_SORT, lsGet, lsSet, POLL_MIN_MS, POLL_MS, RECENT_DONE_MS, SAVED_MS };
