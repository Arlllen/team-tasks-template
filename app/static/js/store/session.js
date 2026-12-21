// The language, the session, the poll's timer, the deep link through sign-in and
// `init` (TT-48: part of store.js). The three `let`s below are written by `init`,
// so they live here (an imported binding is read-only): the poll's period, the
// forced flight (celebrate.js reads it), the last pointer-down (poll.js reads it).
import { api, ApiError } from '../api.js';
import { parseFlyParam } from '../fly.js';
import { detectLang, initialLang, isLang } from '../i18n.js';
import { textStep } from '../prefs.js';
import { isSubtask } from '../tree.js';
import { intendedPath, isPersonal, landingView, MINE, personalShows, shownView, tabFromUrl, viewFromParams } from '../views.js';
import { closeTask, revealSelected } from './drawer.js';
import { loadCols, loadPrefs, updateLayout, watchSlotWidth } from './layout.js';
import { loadBoards, loadStatuses, loadTasks, loadUsers, refreshAll } from './poll.js';
import { nests } from './rows.js';
import { BOT_LOGIN_URL, INTENDED_TTL_MS, LS_BOARD, LS_INTENDED, LS_LANG, lsGet, lsSet, POLL_MIN_MS, POLL_MS, store } from './state.js';
import { handleError, showError } from './toasts.js';
import { loadExpanded, loadSort, onPopState, prefillMine, resetView, setExpanded, syncUrl } from './view.js';

let pollMs = POLL_MS;
let forcedFly = null;
let pointerAt = -Infinity; // performance.now() of the last pointer-down
let keyAt = -Infinity; // TT-69: performance.now() of the last key-down

// TT-69 (UX round 3, F4e): whether the page's last input was the pointer (a pick or a
// click) rather than a key: a create row's menu closed by a pointer gives the focus to
// the row's title (Enter then creates), one closed from the keyboard to its trigger.
export function lastInputPointer() {
  return pointerAt > keyAt;
}

// The page's language. Only an explicit choice (the switcher) is remembered
// in this browser; a guess made on load (the server's `effective_lang`, the
// browser's languages) is applied and never stored, so the next load guesses
// again (review of TT-25, S5).
function applyLang(lang, { remember = false } = {}) {
  store.lang = lang;
  if (remember) lsSet(LS_LANG, lang);
  document.documentElement.lang = lang;
}

// The switcher (TT-25): the choice is the person's, so it also goes to the
// server (`PATCH /api/me {lang}`, TT-24) and the bot follows. A refused write
// shows the usual error and the page stays in the picked language; the
// server's value is rolled back in the page, so a second click tries again
// (review of TT-25, S4). Only a server without the endpoint (404 / 405, before
// TT-24) is ignored.
export function setLang(lang) {
  if (!isLang(lang)) return;
  applyLang(lang, { remember: true });
  store.menu = null;
  const me = store.me;
  if (store.auth !== 'in' || !me || me.lang === lang) return;
  const before = me.lang;
  me.lang = lang;
  api('PATCH', '/api/me', { lang }).catch((err) => {
    if (err instanceof ApiError && (err.status === 404 || err.status === 405)) return;
    if (store.me === me && me.lang === lang) me.lang = before;
    handleError(err, 'error.save');
  });
}

// ---------------------------------------------------------------- session

function signedOut() {
  store.auth = 'out';
  store.botUrl = null;
  store.me = null;
  store.sort = null;
  store.expanded = {};
  store.subDrafts = {};
  store.pieceDrafts = {}; // TT-63: the drawer's subtask drafts go with the nested row's
  store.piecePeople = {}; // TT-72: and the people picked for them
  store.nameDialog = null; // TT-52
  closeTask({ url: false, focus: false });
  resetView();
}

export async function logout() {
  try {
    await api('POST', '/auth/logout');
  } catch {
    /* the cookie may already be gone; the page shows the login card either way */
  }
  signedOut();
  store.board = MINE;
  syncUrl();
}

let pollTimer = null;

function pollNow() {
  if (document.visibilityState === 'visible' && store.auth === 'in' && store.pending === 0) {
    refreshAll({ poll: true, taskId: store.selectedId });
  }
}

function startPolling() {
  window.clearInterval(pollTimer);
  pollTimer = window.setInterval(pollNow, pollMs);
  document.addEventListener('visibilitychange', pollNow);
}

// ---------------------------------------------------------------- the deep link through sign-in

// TT-61: `tab` too, the fourth key of a place (views.js viewSearch), so a
// server redirect to `/?board=x&tab=done` never replays an older record.
const DEEP_KEYS = ['task', 'board', 'view', 'tab'];

function hasDeepLink(params) {
  return DEEP_KEYS.some((key) => params.has(key));
}

// Called when the login card shows and when "Open the bot" is pressed: the
// link (?task= / ?board= / ?view=) survives the trip through Telegram. The
// bot's sign-in link usually opens in a NEW tab, which has its own
// sessionStorage, so the same record also goes to localStorage.
export function rememberIntended() {
  const params = new URLSearchParams(window.location.search);
  params.delete('lang');
  if (!hasDeepLink(params)) return;
  const record = JSON.stringify({ search: `?${params.toString()}`, at: Date.now() });
  try {
    window.sessionStorage.setItem(LS_INTENDED, record);
  } catch {
    /* blocked storage: the link is just not restored */
  }
  lsSet(LS_INTENDED, record);
}

// TT-61: the same link also rides on the login card's button, so it survives a
// sign-in that ends in ANOTHER browser (the link was tapped in Telegram's, the
// bot's button opens the system one): the server keeps the place under a short
// code for 60 minutes (`POST /auth/bot-link`), the button becomes
// `t.me/<bot>?start=login_<code>`, and the login link the bot mints from it lands
// there. Until the answer comes, and on any failure, the button stays the plain
// `?start=login` (the record above still restores the link in this browser).
async function carryIntended() {
  const next = intendedPath(new URLSearchParams(window.location.search));
  if (!next) return;
  try {
    const answer = await api('POST', '/auth/bot-link', { next });
    const url = answer && typeof answer.url === 'string' ? new URL(answer.url) : null;
    if (url && url.protocol === 'https:' && url.hostname === 't.me' && BOT_LOGIN_URL && store.auth === 'out') store.botUrl = url.href;
  } catch {
    /* the plain button stays */
  }
}

// TT-102: the ways in besides Telegram; a failure leaves the card Telegram-only.
async function loadSignInOptions() {
  try {
    const options = await api('GET', '/auth/options');
    store.microsoft = Boolean(options && options.microsoft === true);
  } catch {
    store.microsoft = false;
  }
}

function takeIntended() {
  let raw = null;
  try {
    raw = window.sessionStorage.getItem(LS_INTENDED);
    window.sessionStorage.removeItem(LS_INTENDED);
  } catch {
    raw = null;
  }
  raw = raw || lsGet(LS_INTENDED);
  lsSet(LS_INTENDED, null);
  try {
    const record = JSON.parse(raw || 'null');
    if (record && Date.now() - record.at < INTENDED_TTL_MS) return new URLSearchParams(record.search);
  } catch {
    /* a broken record is dropped */
  }
  return null;
}

export async function init() {
  let params = new URLSearchParams(window.location.search);
  const pollParam = Number(params.get('poll'));
  if (Number.isFinite(pollParam) && pollParam >= POLL_MIN_MS && pollParam <= POLL_MS) pollMs = pollParam;
  forcedFly = parseFlyParam(params.get('fly'));
  const langParam = params.get('lang');
  store.lang = detectLang(
    isLang(langParam) ? langParam : lsGet(LS_LANG),
    navigator.languages || [navigator.language],
  );
  document.documentElement.lang = store.lang;

  // The text size boot.js applied before the first paint (this browser's last choice).
  store.textStep = textStep(document.documentElement.getAttribute('data-text'));
  updateLayout();
  window.addEventListener('resize', updateLayout);
  watchSlotWidth();

  try {
    store.me = await api('GET', '/api/me');
  } catch (err) {
    store.auth = err instanceof ApiError && err.status === 401 ? 'out' : 'error';
    if (store.auth === 'out') {
      rememberIntended();
      await Promise.all([carryIntended(), loadSignInOptions()]);
    }
    return;
  }
  // Signed in (TT-25): the person's choice stored with the server wins, and a
  // choice this browser remembered is dropped then (the server holds it now);
  // without one: an explicit choice made in this browser, then the server's
  // guess (`effective_lang`), then the browser's languages. The result is
  // applied, never stored: only the switcher stores (review of TT-25, S5).
  // `?lang=` stays a per-load override, neither stored nor written back.
  if (isLang(store.me.lang)) lsSet(LS_LANG, null);
  loadPrefs();
  if (!isLang(langParam)) {
    applyLang(initialLang(store.me, lsGet(LS_LANG), navigator.languages || [navigator.language]));
  }
  if (!hasDeepLink(params)) {
    const intended = takeIntended();
    if (intended) params = intended;
  } else {
    takeIntended(); // an explicit link wins; a stale record must not fire later
  }
  try {
    // TT-38b: the statuses come with the boards; without them the page runs on the four.
    await Promise.all([loadBoards(), loadUsers(), loadStatuses().catch(() => {})]);
  } catch (err) {
    store.auth = 'error';
    handleError(err, 'error.load');
    return;
  }
  store.auth = 'in';

  // A board slug, or My tasks; an empty or unknown board (the old "All boards"
  // link or a stored choice from before TT-25) falls back to My tasks, and so
  // does a stored I asked while that view is hidden (TT-39b, views.js
  // SHOW_ASKED_VIEW; `?view=asked` already reads as My tasks).
  let board = viewFromParams(params);
  if (board === null) board = shownView(lsGet(LS_BOARD) || MINE);
  if (!isPersonal(board) && !store.boards.some((item) => item.slug === board)) board = MINE;
  store.board = board;
  // TT-33 (F2): the tab is the address's alone (`tab=done`), else Open.
  store.tab = tabFromUrl(params);

  const taskParam = params.get('task');
  let linked = null;
  if (taskParam && /^\d{1,18}$/.test(taskParam)) {
    const id = Number(taskParam);
    try {
      const full = await api('GET', `/api/tasks/${id}`);
      // A task link (a bot notification, a refresh, a pasted URL) keeps the
      // person's view when it lists the task, else opens the task's board
      // (TT-28, UX round 1 F3: three of four users lost "My tasks" to a link),
      // on the tab the address names (TT-33: a Done task opens over Open).
      // TT-36 (review MF1): My tasks also lists the frame of my pieces, so a
      // piece I am not on is judged by its parent, read once (views.js `framedOnMine`).
      const meId = store.me ? store.me.id : null;
      const judgeParent = store.board === MINE && store.tab !== 'done' && isSubtask(full) && !personalShows(MINE, full, meId);
      const parent = judgeParent ? await api('GET', `/api/tasks/${full.parent_id}`).catch(() => null) : null;
      const landing = landingView(full, { view: store.board, meId, boards: store.boards, tab: store.tab, parent });
      store.board = landing.board;
      store.tab = landing.tab;
      store.selectedId = id;
      store.opener = { id, phone: store.phone };
      store.detail = full;
      linked = full;
    } catch (err) {
      if (err instanceof ApiError && err.status === 404) showError('error.taskNotFound', { id });
      else handleError(err, 'error.load');
    }
  }
  prefillMine();
  // A task link never rewrites the stored view (TT-28, F3): the next plain
  // visit opens where the person was, not where a link took them.
  if (!taskParam) lsSet(LS_BOARD, store.board);
  loadSort();
  loadCols();
  loadExpanded();
  syncUrl();
  window.addEventListener('popstate', onPopState);
  document.addEventListener('pointerdown', () => { pointerAt = performance.now(); }, true);
  document.addEventListener('keydown', () => { keyAt = performance.now(); }, true);
  await loadTasks();
  // A linked subtask opens with its parent expanded (TT-17), once the list is in: on My
  // tasks (TT-36) a parent with a piece of mine is open by itself, and no choice is written.
  if (linked && isSubtask(linked) && nests()) setExpanded(linked.parent_id, true);
  if (linked) revealSelected();
  startPolling();
}

export { forcedFly, pointerAt, signedOut };
