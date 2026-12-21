// The dashboard's root: the frozen Questera chrome from the kit, then the
// login card, the desktop board (Arm A) or the phone list, the drawer, the
// delete dialog and the toast. State and writes live in store.js.
import {
  ContextBlock,
  ContextRow,
  Disc,
  HeadCell,
  LoadRow,
  NewTaskRow,
  RowMenu,
  TaskBlock,
  TaskPanel,
  TaskRow,
  menuOpen,
  toggleMenu,
} from './components.js';
import { minutesSince, pageTitle } from './format.js';
import { openStatuses } from './statuses.js';
import { deleteChanged, deleteQuestion, deleteWaiting, LANGS, translatePlural } from './i18n.js';
import { deleteFamily } from './revision.js';
import { Lightbox } from './components/lightbox.js';
import { NameDialog } from './components/name.js';
import { carriesFiles } from './files.js';
import { StatusesDialog } from './components/statuses.js';
import { BoardsDialog, FirstBoard } from './components/boards.js';
import { TeamDialog } from './components/team.js';
import { noBoards } from './boards.js';
import { closeViewers, ViewersDialog } from './components/viewers.js';
import { BoardTag, LockMark } from './components/board.js';
import { DrawerGrip, Gear, focusGear, microsoftUrl } from './settings.js';
import { sortArrow } from './order.js';
import { titleWidth } from './prefs.js';
import { AUTHOR, DUE_OPTIONS, OVERDUE, PERIODS, donePiecesOfOpenParents, isPersonal, personalCounts, personalViews, showsLoad, emptyKind as whyEmpty } from './views.js';
import {
  ASKED,
  APP_NAME,
  BOT_LOGIN_URL,
  MINE,
  SESSION_DAYS,
  activeSort,
  boardName,
  canReorder,
  clearFilters,
  clearPerson,
  clearSearch,
  clearStatus,
  closeLightbox,
  closeNameDialog,
  closeRowMenu,
  closeBoardsDialog,
  closeTeamDialog,
  closeStatusesDialog,
  closeTask,
  fitTable,
  cycleSort,
  deleteTask,
  dismissToast,
  drawerPx,
  drawerReflows,
  filterBy,
  filterOptions,
  filtersActive,
  focusRow,
  holdToast,
  init,
  isAsked,
  isMine,
  logout,
  openNameDialog,
  openTask,
  overdueCount,
  ownTasks,
  personById,
  personName,
  releaseToast,
  rememberIntended,
  resetSort,
  searchHasHits,
  selectBoard,
  selectTab,
  setLang,
  showAuthor,
  shownCount,
  shownSplit,
  store,
  t,
  undoDone,
  undoRemoved,
  visibleRows,
  visibleTasks,
} from './store.js';

const { createApp } = window.Vue;

const on = (flag) => (flag ? '' : null);

// The delete dialog names a parent's subtasks (TT-17): up to this many titles, then "and N more".
const DIALOG_PIECES = 5;

// Inside a view the tabs are Open and Done; "My tasks" is a view of its own
// (the first entry of the board switcher), not a tab.
const TABS = [
  { key: 'open', label: 'tab.open' },
  { key: 'done', label: 'tab.done' },
];

// The first task of the list: its title in the table, the first card on the phone.
const firstTask = () => document.querySelector('.tt-table tbody tr[data-id] .tt-title, .tt-list .tt-block[data-id]');

// The flags come verbatim from the kit frame; RU is the pig emoji (owner's decision).
const LangGlyph = {
  name: 'LangGlyph',
  props: { code: { type: String, required: true } },
  template: `<svg v-if="code === 'en'" class="tt-flag" viewBox="0 0 60 30" preserveAspectRatio="xMidYMid slice" aria-hidden="true"><rect class="f-b" width="60" height="30"/><path class="f-w" d="M0 0L60 30M60 0L0 30" stroke-width="6"/><path class="f-r" d="M0 0L60 30M60 0L0 30" stroke-width="2"/><path class="f-w" d="M30 0V30M0 15H60" stroke-width="10"/><path class="f-r" d="M30 0V30M0 15H60" stroke-width="6"/></svg><svg v-else-if="code === 'uk'" class="tt-flag" viewBox="0 0 3 2" aria-hidden="true"><rect class="f-ub" width="3" height="1"/><rect class="f-uy" y="1" width="3" height="1"/></svg><span v-else class="tt-lang-emoji" aria-hidden="true">🐖</span>`,
};

// The code next to the flag. TT-28 (UX round 1, F6): Ukrainian reads `UA`,
// the country code the team knows, not the language code `UK` ("reads as
// Britain"); the owner may veto: this constant is the revert.
const LANG_CODES = { en: 'EN', uk: 'UA', ru: '' };

const App = {
  name: 'App',
  components: { BoardsDialog, FirstBoard, TeamDialog, ContextBlock, ContextRow, Disc, DrawerGrip, Gear, HeadCell, LangGlyph, Lightbox, LoadRow, NameDialog, NewTaskRow, RowMenu, StatusesDialog, TaskBlock, TaskPanel, TaskRow, ViewersDialog, BoardTag, LockMark },
  setup() {
    return { store, t, on, TABS, OVERDUE, DUE_OPTIONS, PERIODS, LANGS, LANG_CODES, APP_NAME, BOT_LOGIN_URL, SESSION_DAYS, MINE, AUTHOR, menuOpen, personName, holdToast, releaseToast };
  },
  data() {
    return { cancelRing: false };
  },
  computed: {
    // TT-102: the card's Microsoft button, carrying the place the address names (`next`).
    microsoftHref() {
      return microsoftUrl(window.location.search);
    },
    // The Open tab's status filter: the statuses that keep a task open, in the list's order
    // (TT-38b: the team's own among them, as typed); Done and any status that closes a task
    // live only in the Done tab, so the filter never offers them.
    openStatuses() {
      return openStatuses();
    },
    tableSig() {
      return JSON.stringify([store.cols, this.showAuthor, this.showLabel, this.showBoard, store.textStep, store.slotWidth, store.board, store.tab, this.drawerReflow, this.frame, store.listReady]);
    },
    // TT-34b: with a width set the title is pinned and the table is the sum of
    // its columns (the room left in the sheet stays empty on the right).
    tableStyle() {
      if (titleWidth(store.cols) !== null) return { width: '0px' }; // fixed layout: the table is the sum of its columns, content ignored
      return store.tableMin ? { minWidth: `${store.tableMin}px` } : null;
    },
    // TT-104: signed in with no board at all (a new team): the empty page.
    empty() {
      return noBoards(store.auth, store.boards);
    },
    frame() {
      if (store.auth === 'out' || store.auth === 'error') return 'login';
      return store.phone ? 'mobile' : 'board';
    },
    // My tasks (the only view across boards since TT-25 removed "All boards")
    // shows the Board column and the board picker in the create row.
    mine() {
      return isMine();
    },
    // TT-39: the "I asked" view (no create row, no drag).
    asked() {
      return isAsked();
    },
    // The table's columns (TT-25): below NARROW_QUERY the Label column folds
    // away, and the Board column of My tasks with it (its picker moves into
    // the create row's title cell). TT-28: also beside a drawer that reflows the table.
    showLabel() {
      return !store.narrow;
    },
    showBoard() {
      return this.mine && !store.narrow;
    },
    // TT-39: the Author column after People (folds with Label, and on a table up to AUTHOR_PX).
    showAuthor() {
      return showAuthor();
    },
    // The desktop drawer is open (TT-28, F12), and from REFLOW_QUERY up the page
    // makes room for it (`data-reflow`); below, it overlays the table (review MF2).
    drawerOpen() {
      return Boolean(store.detail) && this.frame === 'board';
    },
    drawerReflow() {
      return this.drawerOpen && drawerReflows();
    },
    // TT-31: the drawer's width (the person's, dragged or keyed, else the default)
    // drives --drawer-w, which sizes the drawer and the page's reflow padding.
    frameStyle() {
      return this.frame === 'board' && store.auth === 'in' ? { '--drawer-w': `${drawerPx()}px` } : null;
    },
    // TT-57: the team's load, between the context line and the table, on the load board only.
    showLoad() {
      return store.auth === 'in' && showsLoad(store.board, store.boards);
    },
    // My tasks, then I asked while views.js SHOW_ASKED_VIEW is on (TT-39b: hidden), then the boards.
    pills() {
      const personal = personalViews().map((slug) => ({ slug, name: t(slug === ASKED ? 'board.asked' : 'board.mine') }));
      return [...personal, ...store.boards];
    },
    // TT-93: the phone's picker wears the desktop pill's padlock (the SVG, the house
    // orange) over its left edge while a private board is chosen; the options stay plain
    // text (a native option cannot hold the SVG, and the emoji renders gold).
    pickedPrivate() {
      return store.boards.some((b) => b.slug === store.board && b.private);
    },
    // The date column is the deadline on Open and the closing day on Done (TT-28, F16).
    dateCol() {
      return store.tab === 'done' ? 'closed' : 'deadline';
    },
    // The line names the view and counts what the tab lists (TT-23):
    // "Design · 9 open" on Open, "Design · 1 done" on Done,
    // "My tasks · 5 open across 3 boards" (or "... done across ...").
    // TT-28: then the overdue count while there is one, then "showing N"
    // while a filter is on.
    // TT-33 (UX round 2, F5): the filtered part counts what it names: with a
    // person chosen, that person's rows ("Design · 8 open · Anna has 3
    // here", "My tasks · ... · with Anna: 2"), else "showing N" of the rows
    // that match (a parent kept only as context and a Done piece under its
    // open parent are not counted); a board's Done tab names the Done pieces
    // of open parents it lists ("1 done · plus 2 subtasks").
    // TT-69 (UX round 3, F9): a person's part counts like the board: the top-level rows,
    // then the matching pieces ("asked by Anna Kh.: 6 · plus 3 subtasks").
    filterPart() {
      if (!filtersActive() || !store.listReady) return '';
      const person = this.person;
      if (!person) return ` · ${t('context.shown', { n: shownCount() })}`;
      const { top: n, pieces } = shownSplit();
      const plus = pieces ? ` · ${translatePlural(store.lang, 'count.plusPieces', pieces)}` : '';
      // TT-39: "asked by Anna: 2" in the filter's "asked by" mode.
      if (filterBy() === AUTHOR) return ` · ${t('context.askedBy', { name: personName(person), n })}${plus}`;
      return ` · ${t(isPersonal(store.board) ? 'context.with' : 'context.personHere', { name: personName(person), n })}${plus}`;
    },
    person() {
      return store.filters.assignee ? personById(Number(store.filters.assignee)) : null;
    },
    // TT-39 (U3): everyone on this view's tasks, assignees and authors, pending people included.
    filterPeople() {
      return filterOptions();
    },
    // TT-39: the person filter's mode select ("Assignee" / "Author") shows once a
    // person is chosen, on every view but I asked (where every task is mine).
    showRole() {
      return Boolean(store.filters.assignee) && store.board !== ASKED;
    },
    // The view's name: the switcher's pill, the context line, the tab title (TT-39: I asked too).
    viewName() {
      if (store.board === MINE) return t('board.mine');
      if (store.board === ASKED) return t('board.asked');
      return boardName(store.board);
    },
    // TT-33 (B4): after a poll that could not reach the server, the line says how old the list is.
    staleNote() {
      const sync = store.sync;
      if (!sync.failed || !sync.at) return '';
      const n = minutesSince(sync.at, sync.checked);
      return n ? translatePlural(store.lang, 'stale.minutes', n) : t('stale.justNow');
    },
    contextLine() {
      if (store.auth !== 'in') return '';
      const counted = (n) => translatePlural(store.lang, store.tab === 'done' ? 'count.done' : 'count.open', n);
      const overdue = overdueCount();
      const late = overdue ? ` · ${translatePlural(store.lang, 'count.overdue', overdue)}` : '';
      const shown = this.filterPart;
      if (isPersonal(store.board)) {
        if (!store.listReady) return '';
        const view = this.viewName;
        const mine = personalCounts(store.tasks); // TT-36: my rows, never the frame around my pieces
        if (!mine.count) return t('context.view', { view, count: counted(0) }) + late + shown;
        const across = translatePlural(store.lang, 'count.across', mine.boards);
        return t('context.mine', { view, count: counted(mine.count), across }) + late + shown;
      }
      const view = boardName(store.board);
      if (store.tab === 'done') {
        // The Done tab counts what it lists at the top level (a Done subtask under its parent is a piece, not a task of the board),
        // then the Done pieces of parents that are still open (TT-33, F5c).
        if (!store.listReady) return '';
        const done = store.tasks.filter((task) => !task.parent_id).length;
        const pieces = donePiecesOfOpenParents(store.tasks);
        const plus = pieces ? ` · ${translatePlural(store.lang, 'count.plusPieces', pieces)}` : '';
        return t('context.view', { view, count: counted(done) }) + plus + shown;
      }
      if (!store.boards.length) return '';
      const count = store.board
        ? (store.boards.find((board) => board.slug === store.board) || {}).open_count || 0
        : store.boards.reduce((sum, board) => sum + (board.open_count || 0), 0);
      return t('context.view', { view, count: counted(count) }) + late + shown;
    },
    // TT-17: the rows of the table and of the phone list (a parent, its subtasks
    // under it when expanded, an "Add subtask" row, a context row for a parent
    // that is not in this list), and the tasks among them.
    rows() {
      return visibleRows();
    },
    visible() {
      return visibleTasks();
    },
    // The table's columns: the empty cells of a context row keep the grid.
    colCount() {
      return 4 + (this.showAuthor ? 1 : 0) + (this.showLabel ? 1 : 0) + (this.showBoard ? 1 : 0);
    },
    // TT-26: the header sort in force, and whether the rows can be dragged
    // (a board's Open tab in its own order; never under a sort).
    sortState() {
      return activeSort();
    },
    reorder() {
      return canReorder();
    },
    // The line under the table while a sort is on (TT-33, UX round 2 F10: it
    // read like a manual): the column and an arrow, "Sorted: Status ↑", then
    // a link back to the board order (what the third header click does).
    // My tasks says it in its context line instead (sortNote).
    sortHint() {
      const sort = this.sortState;
      if (!sort || store.board === MINE) return '';
      return `${t('sort.hint', { col: t(`col.${sort.key}`) })} ${sortArrow(sort)}`;
    },
    // TT-36: My tasks' sort note, at the end of its context line (the top of a
    // long list, where a teammate looks): its own order named on the Open tab
    // ("Sorted: urgency"); a header sort, a lens that is never remembered, with
    // the way back ("Sorted: Title ↑ Back to urgency"; on the Done tab back to
    // the latest done first). Nothing on the Done tab in its own order.
    sortNote() {
      if (store.board !== MINE || !store.listReady) return null;
      const sort = this.sortState;
      if (sort) {
        const text = `${t('sort.hint', { col: t(`col.${sort.key}`) })} ${sortArrow(sort)}`;
        return { text, reset: t(store.tab === 'done' ? 'sort.resetDone' : 'sort.resetUrgency') };
      }
      return store.tab === 'open' ? { text: t('sort.urgency'), reset: '' } : null;
    },
    labelOptions() {
      const labels = new Set();
      for (const task of ownTasks()) if (task.label) labels.add(task.label);
      if (store.filters.label) labels.add(store.filters.label);
      return [...labels].sort((a, b) => a.localeCompare(b));
    },
    // The empty list (TT-28, UX round 1 F5): a search with no hit, or the
    // selects hiding every task, each rendered where the rows were with its
    // way back; the plain empty texts (nothing to hide) stay under the table.
    // A search that has hits the selects hide is the filters' doing (review
    // S2: "no match" was a lie there, and "Clear search" threw the word away).
    // TT-33 (F5d): the person filter alone emptying the list gets the
    // person's own sentence and "Show everyone" (it used to blame the filters
    // when the person simply had nothing here); views.js `emptyKind`.
    // TT-69 (F2): the status filter alone on Overdue / Due this week / Due next week says
    // that nothing is due ('when'), with "Show all" clearing the status alone.
    emptyKind() {
      if (!store.listReady || this.visible.length) return '';
      const q = store.filters.q.trim();
      const person = Boolean(store.filters.assignee);
      const selects = filtersActive({ search: false, person: false });
      const status = store.tab === 'open' ? store.filters.status : '';
      const otherSelects = Boolean(store.filters.label || (store.tab === 'done' && store.filters.period));
      return whyEmpty({ search: q, selects, person, searchHits: q ? searchHasHits(q) : false, status, otherSelects });
    },
    emptyRowText() {
      if (this.emptyKind === 'when') return t(`empty.when.${store.filters.status}`);
      if (this.emptyKind === 'search') return t('empty.search', { q: store.filters.q.trim() });
      if (this.emptyKind === 'filters') return t('empty.filtered');
      if (this.emptyKind === 'person') {
        const name = this.person ? personName(this.person) : '';
        if (filterBy() === AUTHOR) return t('empty.personAsked', { name });
        if (isPersonal(store.board)) return t('empty.personMine', { name });
        return t(store.tab === 'done' ? 'empty.personDone' : 'empty.personOpen', { name });
      }
      return '';
    },
    emptyRowAction() {
      if (this.emptyKind === 'when') return t('empty.showAll');
      if (this.emptyKind === 'search') return t('empty.clearSearch');
      if (this.emptyKind === 'filters') return t('empty.clearFilters');
      if (this.emptyKind === 'person') return t('empty.showEveryone');
      return '';
    },
    emptyText() {
      if (this.emptyKind !== 'plain') return '';
      if (store.board === MINE) return t(store.tab === 'done' ? 'empty.mineDone' : 'empty.mineOpen');
      if (store.board === ASKED) return t(store.tab === 'done' ? 'empty.askedDone' : 'empty.askedOpen');
      return t(`empty.${store.tab}`);
    },
    // The toasts on the screen, the newest first: two at most, a toast with Undo kept under a newer
    // one (store/toasts.js).
    toasts() {
      return [store.toast, store.toastUndo].filter(Boolean);
    },
    // The delete dialog (TT-17): a parent's dialog says "and its N subtasks"
    // and lists their titles (docs/API.md: deleting a parent takes them all).
    dialogPieces() {
      const task = store.detail;
      return task && !task.parent_id ? task.subtasks || [] : [];
    },
    // The dialog was opened before the drawer's details came (review of TT-17,
    // S5): the titles are not known yet, so it says they are loading and the
    // Delete button waits for them.
    dialogLoading() {
      const task = store.detail;
      return Boolean(task) && !task.parent_id && task.subtasks_total > 0 && !Array.isArray(task.subtasks);
    },
    dialogListed() {
      return this.dialogPieces.slice(0, DIALOG_PIECES);
    },
    dialogMore() {
      return Math.max(0, this.dialogPieces.length - DIALOG_PIECES);
    },
    // TT-20b: "and 3 files": the family's files, the numbers its DELETE sends (revision.js `deleteFamily`).
    dialogText() {
      const task = store.detail;
      if (!task) return '';
      const n = task.parent_id ? 0 : task.subtasks_total || this.dialogPieces.length;
      const family = deleteFamily(task);
      return deleteQuestion(store.lang, task, n, family ? family.files : task.attachments_count || 0);
    },
    // TT-63 (R2): the family changed after the dialog opened (the server's 409
    // `confirm_stale`, nothing deleted): the dialog says what would go now and asks again.
    dialogChanged() {
      const stale = store.deleteStale;
      if (!stale || !store.detail || stale.id !== store.detail.id) return '';
      return deleteChanged(store.lang, stale.family);
    },
    // Review MF1: the second ask's Delete waits a beat (store/writes.js ASK_AGAIN_MS), so the
    // tail of a double click cannot confirm what the line above it just said.
    dialogSettling() {
      return Boolean(store.deleteStale && !store.deleteStale.ready);
    },
    // The dialog's second line names the assignees (TT-28, UX round 1 F10: "It does not say that <name> is assigned").
    dialogPeople() {
      const task = store.detail;
      if (!task) return '';
      const names = (task.assignees || []).map(personName).join(', ');
      return t('dialog.assignees', { names: names || t('value.unassigned') });
    },
    // TT-95: the open tasks waiting for it, which the delete unblocks (i18n.js `deleteWaiting`).
    dialogWaiting() {
      return deleteWaiting(store.lang, store.detail);
    },
    // The tab says where you are (TT-25, owner): "Design · <app>", "Design · Done ·
    // <app>", "#12 <title> · Design", "Sign in · <app>", in the UI's language; the
    // app's name is the instance's (APP_NAME, TT-103).
    docTitle() {
      const app = APP_NAME;
      if (store.auth === 'out' || store.auth === 'error') return pageTitle({ app, signIn: t('title.signIn') });
      if (store.auth !== 'in') return app;
      if (store.detail) {
        return pageTitle({ app, task: { id: store.detail.id, title: store.detail.title, view: boardName(store.detail.board) } });
      }
      return pageTitle({ app, view: this.viewName, done: store.tab === 'done' ? t('tab.done') : '' });
    },
  },
  watch: {
    // TT-34: the table's min-width and the sheet's sideways scroll follow the
    // columns on the screen (widths, folds, text size, the drawer's reflow).
    tableSig: {
      handler() {
        this.$nextTick(() => fitTable());
      },
      immediate: true,
    },
    docTitle: {
      handler(title) {
        document.title = title;
      },
      immediate: true,
    },
    // The dialog opens with Cancel focused AND showing the focus ring (the
    // mockup's [data-focus-visible]), whatever device opened it.
    'store.confirmDelete'(open) {
      this.cancelRing = open;
      store.deleteStale = null; // TT-63: a dialog opened (or gone) asks about the family as it is
      if (open) this.$nextTick(() => this.$refs.cancel && this.$refs.cancel.focus());
      else store.menuDelete = null; // deleted, or the drawer moved on
    },
    // TT-63 (R2): the family changed meanwhile and nothing was deleted: the dialog asks
    // again, with the focus (and its ring) back on Cancel, as when it opened.
    'store.deleteStale'(stale) {
      if (!stale) return;
      this.cancelRing = true;
      this.$nextTick(() => this.$refs.cancel && this.$refs.cancel.focus());
    },
  },
  mounted() {
    document.addEventListener('keydown', this.onKeydown);
    document.addEventListener('mousedown', this.onMousedown);
    // TT-20b: files dropped anywhere but on the open task are refused (the browser would leave
    // the page to show the file); the drawer's own drop handles them first.
    document.addEventListener('dragover', this.onStrayDrop);
    document.addEventListener('drop', this.onStrayDrop);
    // The room the toasts take at the bottom (their stack, its offset and a gap; 0 with none):
    // --toast-room on the root, where the phone sheet ends above them (app.css).
    const stack = document.querySelector('.tt-toast-stack');
    if (stack && typeof ResizeObserver !== 'undefined') {
      new ResizeObserver(() => {
        const height = stack.getBoundingClientRect().height;
        const room = height ? height + (parseFloat(getComputedStyle(stack).bottom) || 0) + (parseFloat(getComputedStyle(stack).rowGap) || 0) : 0;
        document.documentElement.style.setProperty('--toast-room', `${Math.ceil(room)}px`);
      }).observe(stack);
    }
    init();
  },
  methods: {
    colStyle(key) {
      const width = key === 'title' ? titleWidth(store.cols) : store.cols[key];
      return width ? { width: `${width}px` } : null;
    },
    boardHref(slug) {
      if (slug === MINE) return '/?view=mine';
      if (slug === ASKED) return '/?view=asked';
      return `/?board=${encodeURIComponent(slug)}`;
    },
    toBot() {
      rememberIntended();
    },
    pickBoard(slug) {
      selectBoard(slug);
    },
    pickTab(key) {
      selectTab(key);
    },
    sortBy(col) {
      cycleSort(col);
    },
    // TT-33 review S1: the link leaves with the hint, so the focus goes to the
    // header of the column that was sorted (where the third header click keeps
    // it), else the first sortable header; never to the page's body.
    unsort() {
      const key = this.sortState ? this.sortState.key : null;
      resetSort();
      this.$nextTick(() => {
        const head = (key && document.querySelector(`.tt-table th[data-col="${key}"] .tt-sort`)) || document.querySelector('.tt-table th .tt-sort');
        if (head) head.focus();
      });
    },
    langClick(code) {
      if (this.frame === 'mobile') toggleMenu('lang', 'bar');
      else setLang(code);
    },
    pickLang(code) {
      setLang(code);
    },
    logout() {
      logout();
    },
    // TT-52: the name in the bar opens the "Your name" dialog (a click, Enter or Space).
    rename() {
      openNameDialog('bar');
    },
    goHome() {
      closeTask();
    },
    // TT-33 (F7): the page's first Tab stop jumps over the bar, the switcher and the
    // filters to the first task (its title; the first card on the phone): 2 actions, was 24.
    skipToTasks() {
      const first = firstTask();
      if (first) first.focus();
    },
    // Review S3: Cancel after the row menu's Delete closes the drawer the menu
    // opened and gives the focus back to the row (closeTask returns it to the
    // opener); after the drawer's own Delete the focus goes back to that link.
    cancelDelete() {
      const from = store.menuDelete;
      store.menuDelete = null;
      store.confirmDelete = false;
      if (from && from.opened && store.selectedId === from.id) closeTask();
      else if (from) focusRow(from.id);
      else this.$nextTick(() => document.querySelector('.tt-delete a') && document.querySelector('.tt-delete a').focus());
    },
    // The click's `detail`: the second click of a double click confirms nothing (review MF1).
    confirmDelete(event) {
      deleteTask({ clicks: event ? event.detail : 1 });
    },
    toastText(toast) {
      if (toast.kind === 'done') {
        // A subtask's Done names the parent (TT-17, UX round 1).
        return toast.parent ? t('toast.doneIn', { title: toast.title, parent: toast.parent }) : t('toast.done', { title: toast.title });
      }
      if (toast.kind === 'closed') {
        // TT-38b: another status that closes the task, by its name ("Cancelled: <title>").
        const vars = { status: t('status.' + toast.status), title: toast.title, parent: toast.parent };
        return t(toast.parent ? 'toast.closedIn' : 'toast.closed', vars);
      }
      if (toast.kind === 'created') {
        // TT-33 (F2): a task My tasks will not list says which board it went to.
        const vars = { id: toast.taskId, title: toast.title, board: toast.board };
        return t(toast.board ? 'toast.createdOn' : 'toast.created', vars);
      }
      if (toast.kind === 'deleted') return t('toast.deleted', { id: toast.taskId, title: toast.title });
      if (toast.kind === 'removed') return t('toast.removed', { name: toast.name });
      if (toast.kind === 'reopened') return t('toast.reopened', { title: toast.title });
      return toast.text;
    },
    // A toast offers "Open" for a task that is not on this list (TT-25: created away; TT-28: back to Open from the Done tab).
    toastOpens(toast) {
      return toast.kind === 'created' || toast.kind === 'reopened';
    },
    // The Undo pressed: its own toast's (two may show).
    undo(toast) {
      if (toast.undo && toast.undo.kind === 'people') undoRemoved(toast);
      else undoDone(toast);
    },
    // The empty row's link (TT-28): the search alone, or the selects. The link goes with its row, so the
    // focus moves on, never to the page: Clear search to the search field, the others to the status
    // filter (the Open tab), else to the first task.
    emptyAction() {
      const kind = this.emptyKind;
      if (kind === 'when') clearStatus();
      else if (kind === 'search') clearSearch();
      else if (kind === 'person') clearPerson();
      else clearFilters();
      this.$nextTick(() => {
        const next = kind === 'search' ? document.querySelector('.tt-filters input[type="search"], .tt-mfilters input[type="search"]') : document.querySelector('select.tt-filter-status') || firstTask();
        if (next) next.focus();
      });
    },
    openFromToast(event, toast) {
      if (event.ctrlKey || event.metaKey || event.shiftKey || event.button === 1) return;
      event.preventDefault();
      dismissToast(toast.id);
      if (toast.taskId) openTask(toast.taskId, { keepOpener: true }); // the task is not a row of this list
    },
    // Tab and Shift+Tab cycle between the dialog's two buttons.
    keepFocusInDialog(event) {
      const buttons = [...event.currentTarget.querySelectorAll('button')];
      if (!buttons.length) return;
      const first = buttons[0];
      const last = buttons[buttons.length - 1];
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first.focus();
      }
    },
    onKeydown(event) {
      if (event.key !== 'Escape') return;
      if (store.lightbox) closeLightbox(); // TT-20b: the picture alone, the drawer under it stays
      else if (store.statusesDialog) closeStatusesDialog(); // TT-38b: the window alone (it takes its own Escape first)
      else if (store.boardsDialog) closeBoardsDialog(); // TT-104: the same
      else if (store.teamDialog) closeTeamDialog(); // TT-107: the same
      else if (store.viewers) closeViewers(); // TT-93: the same
      else if (store.nameDialog) closeNameDialog(); // TT-52: the dialog alone, the drawer under it stays
      else if (store.rowMenu) closeRowMenu({ focus: true }); // TT-34: the row menu first, the drawer stays
      else if (store.menu) store.menu = null;
      else if (store.confirmDelete) this.cancelDelete();
      else if (store.selectedId !== null) closeTask();
    },
    onStrayDrop(event) {
      if (event.defaultPrevented || !carriesFiles(event.dataTransfer)) return;
      event.preventDefault();
      if (event.type === 'dragover') event.dataTransfer.dropEffect = 'none';
    },
    onMousedown(event) {
      const target = event.target;
      if (!(target instanceof Element)) return;
      if (store.menu && !target.closest('.tt-pop, [data-menu-anchor], .tt-lang')) store.menu = null;
      if (
        store.selectedId !== null &&
        !store.confirmDelete &&
        !target.closest('.tt-drawer, .tt-msheet, .tt-scrim, .tt-toast, .tt-pop, .tt-topbar, .tt-lightbox, tbody tr[data-id], .tt-block')
      ) {
        closeTask();
      }
    },
  },
  template: `
<div class="tt-frame" :data-frame="frame" data-logo="mark" :data-lang="store.lang" :data-dragging="on(store.drag)" :data-drawer="on(drawerOpen)" :data-reflow="on(drawerReflow)" :data-resizing="on(store.resizing)" :data-col-resizing="on(store.colResizing)" :style="frameStyle">
  <a v-if="store.auth === 'in'" class="tt-skip" href="#surface-slot" @click.prevent="skipToTasks">{{ t('skip.tasks') }}</a>
  <p class="tt-sr" aria-live="polite">{{ store.announce }}</p>
  <div class="tt-fly-dock" aria-hidden="true"><div v-if="store.fly" :key="store.fly.seq" class="tt-fly" :data-variant="store.fly.variant" :data-still="on(store.fly.still)" :style="store.fly.style">
    <div class="tt-fly-path">
      <div class="tt-fly-trail"></div>
      <img class="tt-fly-q" src="/assets/questera-q.svg" alt="">
    </div>
    <span v-for="s in store.fly.sparks" :key="s.i" class="tt-fly-spark" :data-tone="s.tone" :style="s.style"></span>
    <svg class="tt-fly-check" viewBox="0 0 16 16"><path pathLength="1" d="M3 8.6l3.2 3.2L13 4.8"/></svg>
  </div></div>
  <header class="tt-topbar">
    <a class="tt-logo" href="/" @click.prevent="goHome"><img class="tt-logo-mark" src="/assets/questera-q.svg" :alt="APP_NAME"><img class="tt-logo-word" src="/assets/questera-wordmark.svg" :alt="APP_NAME"><span class="tt-app">{{ APP_NAME }}</span></a>
    <span class="tt-spacer"></span>
    <nav class="tt-langs" :aria-label="t('app.language')">
      <a v-for="code in LANGS" :key="code" class="tt-lang" :data-code="code" :href="'/?lang=' + code" :title="t('lang.' + code)" :aria-label="t('lang.' + code)" :aria-current="store.lang === code ? 'true' : null" @click.prevent="langClick(code)"><LangGlyph :code="code"/>{{ LANG_CODES[code] }}<span v-if="frame === 'mobile'" class="tt-lang-caret" aria-hidden="true"> ▾</span></a>
    </nav>
    <button v-if="store.me" class="tt-me" type="button" aria-haspopup="dialog" :aria-expanded="store.nameDialog ? 'true' : 'false'" :aria-label="t('name.button', { name: store.me.name })" :title="t('name.tip')" @click="rename"><Disc :person="store.me"/><span class="tt-name">{{ personName(store.me) }}</span></button>
    <Gear v-if="store.me"/>
    <a v-if="store.me" class="tt-link" href="/" role="button" @click.prevent="logout" @keydown.space.prevent="logout">{{ t('app.logout') }}</a>
  </header>
  <main class="tt-page">
    <section id="surface-slot" class="surface-slot">
      <div v-if="menuOpen('lang', 'bar')" class="tt-pop tt-lang-pop" role="listbox" :aria-label="t('app.language')">
        <div v-for="code in LANGS" :key="code" class="tt-opt tt-lang-opt" role="option" tabindex="0" :aria-selected="store.lang === code" :data-selected="on(store.lang === code)" :aria-label="t('lang.' + code)" @click="pickLang(code)" @keydown.enter.prevent="pickLang(code)"><LangGlyph :code="code"/><span v-if="code !== 'ru'">{{ t('lang.' + code) }}</span></div>
      </div>

      <div v-if="frame === 'login'" class="tt-card">
        <template v-if="store.auth === 'out'"><h1>{{ t(store.microsoft ? 'login.titleAny' : 'login.title') }}</h1><p class="tt-steps">{{ t('login.text', { days: SESSION_DAYS }) }}</p><a v-if="store.botUrl || BOT_LOGIN_URL" class="tt-btn-primary" :href="store.botUrl || BOT_LOGIN_URL" @click="toBot">{{ t('login.button') }}</a><p v-else class="tt-no-bot">{{ t('login.noBot') }}</p><template v-if="store.microsoft"><p class="tt-ms-line">{{ t('login.microsoft') }}</p><a class="tt-btn-primary tt-ms-button" :href="microsoftHref">{{ t('login.microsoftButton') }}</a></template></template>
        <p v-else>{{ t('error.network') }}</p>
      </div>

      <FirstBoard v-else-if="empty"/>

      <template v-else-if="frame === 'board' && store.auth === 'in'">
        <div class="tt-headrow">
          <nav class="tt-switcher"><a v-for="b in pills" :key="b.slug" class="tt-pill" :href="boardHref(b.slug)" :data-selected="on(store.board === b.slug)" :aria-current="store.board === b.slug ? 'page' : null" :data-private="on(Boolean(b.private))" @click.prevent="pickBoard(b.slug)"><BoardTag v-if="b.private" :slug="b.slug"/><template v-else>{{ b.name }}</template></a></nav>
        </div>
        <p class="tt-context">{{ contextLine }}<span v-if="sortNote" class="tt-sort-note"> · <span class="tt-sort-text">{{ sortNote.text }}</span><template v-if="sortNote.reset">{{ ' ' }}<a class="tt-action tt-sort-reset" href="/" role="button" @click.prevent="unsort" @keydown.space.prevent="unsort">{{ sortNote.reset }}</a></template></span><span v-if="staleNote" class="tt-stale"> · {{ staleNote }}</span></p>
        <LoadRow v-if="showLoad"/>
        <div class="tt-board">
        <div class="tt-toolbar">
          <nav class="tt-tabs"><a v-for="tab in TABS" :key="tab.key" class="tt-tab" href="/" :data-selected="on(store.tab === tab.key)" @click.prevent="pickTab(tab.key)">{{ t(tab.label) }}</a></nav>
          <div class="tt-filters">
            <select v-if="store.tab === 'open'" v-model="store.filters.status" class="tt-filter-status" :aria-label="t('col.status')"><option value="">{{ t('filter.statusAny') }}</option><option v-for="s in openStatuses" :key="s" :value="s">{{ t('status.' + s) }}</option><option :value="OVERDUE">{{ t('filter.overdue') }}</option><option v-for="d in DUE_OPTIONS" :key="d.value" :value="d.value">{{ t(d.label) }}</option></select><select v-else v-model="store.filters.period" class="tt-filter-period" :aria-label="t('col.closed')"><option value="">{{ t('period.any') }}</option><option v-for="p in PERIODS" :key="p" :value="p">{{ t('period.' + p) }}</option></select>
            <select v-model="store.filters.label" :aria-label="t('col.label')"><option value="">{{ t('filter.labelAny') }}</option><option v-for="l in labelOptions" :key="l" :value="l">{{ l }}</option></select>
            <select v-model="store.filters.assignee" class="tt-filter-person" :aria-label="t('col.assignees')"><option value="">{{ t('filter.assigneeAny') }}</option><option v-for="u in filterPeople" :key="u.id" :value="String(u.id)">{{ personName(u) }}</option></select><select v-if="showRole" v-model="store.filters.by" class="tt-filter-role" :aria-label="t('filter.role')"><option value="">{{ t('filter.roleAssignee') }}</option><option :value="AUTHOR">{{ t('filter.roleAuthor') }}</option></select>
            <input type="search" v-model="store.filters.q" :placeholder="t('filter.search')" :aria-label="t('filter.search')">
          </div>
        </div>
        <div class="tt-sheet" :data-scroll="on(store.sheetScrolls)">
        <table class="tt-table" :data-dragging="on(store.drag)" :style="tableStyle">
          <colgroup><col class="tt-col-title" :style="colStyle('title')"><col class="tt-col-status" :style="colStyle('status')"><col class="tt-col-people" :style="colStyle('people')"><col v-if="showAuthor" class="tt-col-author" :style="colStyle('author')"><col class="tt-col-date" :style="colStyle('date')"><col v-if="showLabel" class="tt-col-label" :style="colStyle('label')"><col v-if="showBoard" class="tt-col-board"></colgroup>
          <thead><tr><HeadCell col="title" :label="t('col.title')" sortable :sort="sortState" resize="title" @sort="sortBy('title')"/><HeadCell col="status" :label="t('col.status')" sortable :sort="sortState" resize="status" @sort="sortBy('status')"/><HeadCell col="assignees" :label="t('col.assignees')" sortable :sort="sortState" resize="people" @sort="sortBy('assignees')"/><HeadCell v-if="showAuthor" col="author" :label="t('col.author')" sortable :sort="sortState" resize="author" @sort="sortBy('author')"/><HeadCell :col="dateCol" :label="t('col.' + dateCol)" sortable :sort="sortState" resize="date" @sort="sortBy(dateCol)"/><HeadCell v-if="showLabel" col="label" :label="t('col.label')" sortable :sort="sortState" resize="label" @sort="sortBy('label')"/><HeadCell v-if="showBoard" col="board" :label="t('col.board')" sortable :sort="sortState" @sort="sortBy('board')"/></tr></thead>
          <tbody class="tt-rows"><template v-for="row in rows" :key="row.key">
            <TaskRow v-if="row.kind === 'task'" :task="row.task" :with-author="showAuthor" :with-label="showLabel" :with-board="showBoard" :done-tab="store.tab === 'done'" :movable="reorder"
              :depth="row.depth" :last="row.last" :first="row.first" :controls="row.controls" :has-kids="row.hasKids" :kids="row.kids" :done="row.done" :expanded="row.expanded" :tail="row.tail" :muted="row.context" :folding="row.folding"/>
            <ContextRow v-else-if="row.kind === 'context'" :id="row.id" :title="row.title" :kids="row.kids" :cols="colCount" :done-tab="store.tab === 'done'"/>
            <NewTaskRow v-else :parent="row.parentId" :first="row.first" :with-author="showAuthor" :with-label="showLabel" :with-board="showBoard"/>
          </template></tbody>
          <tbody v-if="emptyRowText" class="tt-empty-body"><tr class="tt-empty-row" :data-kind="emptyKind"><td :colspan="colCount"><div class="tt-empty-cell"><span class="tt-empty-text">{{ emptyRowText }}</span><a class="tt-action tt-empty-action" href="/" role="button" @click.prevent="emptyAction" @keydown.space.prevent="emptyAction">{{ emptyRowAction }}</a></div></td></tr></tbody>
          <tbody v-if="store.tab === 'open' && !asked" class="tt-new-body"><NewTaskRow :with-author="showAuthor" :with-label="showLabel" :with-board="showBoard" :board-picker="mine"/></tbody>
        </table>
        </div>
        <p class="tt-sort-hint" aria-live="polite" :data-empty="on(!sortHint)"><template v-if="sortHint"><span class="tt-sort-text">{{ sortHint }}</span> <a class="tt-action tt-sort-reset" href="/" role="button" @click.prevent="unsort" @keydown.space.prevent="unsort">{{ t('sort.reset') }}</a></template></p>
        <p v-if="emptyText" class="tt-empty">{{ emptyText }}</p>
        </div>
        <aside v-if="store.detail" id="tt-drawer" class="tt-drawer" :aria-label="'#' + store.detail.id"><DrawerGrip/><div class="tt-drawer-body"><TaskPanel/></div></aside>
      </template>

      <template v-else-if="frame === 'mobile' && store.auth === 'in'">
        <div v-show="!store.detail">
          <div class="tt-mtoolbar">
            <div class="tt-mhead"><span class="tt-board-pick" :data-private="on(pickedPrivate)"><LockMark v-if="pickedPrivate"/><select class="tt-board-select" :aria-label="t('board.label')" :value="store.board" @change="pickBoard($event.target.value)"><option v-for="b in pills" :key="b.slug" :value="b.slug">{{ b.name }}</option></select></span></div>
            <p class="tt-context">{{ contextLine }}<span v-if="sortNote" class="tt-sort-note"> · <span class="tt-sort-text">{{ sortNote.text }}</span><template v-if="sortNote.reset">{{ ' ' }}<a class="tt-action tt-sort-reset" href="/" role="button" @click.prevent="unsort" @keydown.space.prevent="unsort">{{ sortNote.reset }}</a></template></span><span v-if="staleNote" class="tt-stale"> · {{ staleNote }}</span></p>
            <LoadRow v-if="showLoad"/>
            <nav class="tt-tabs"><a v-for="tab in TABS" :key="tab.key" class="tt-tab" href="/" :data-selected="on(store.tab === tab.key)" @click.prevent="pickTab(tab.key)">{{ t(tab.label) }}</a></nav>
            <div class="tt-mfilters">
              <select v-if="store.tab === 'open'" v-model="store.filters.status" class="tt-filter-status" :aria-label="t('col.status')"><option value="">{{ t('filter.statusAny') }}</option><option v-for="s in openStatuses" :key="s" :value="s">{{ t('status.' + s) }}</option><option :value="OVERDUE">{{ t('filter.overdue') }}</option><option v-for="d in DUE_OPTIONS" :key="d.value" :value="d.value">{{ t(d.label) }}</option></select><select v-else v-model="store.filters.period" class="tt-filter-period" :aria-label="t('col.closed')"><option value="">{{ t('period.any') }}</option><option v-for="p in PERIODS" :key="p" :value="p">{{ t('period.' + p) }}</option></select>
              <select v-model="store.filters.label" :aria-label="t('col.label')"><option value="">{{ t('filter.labelAny') }}</option><option v-for="l in labelOptions" :key="l" :value="l">{{ l }}</option></select>
              <select v-model="store.filters.assignee" class="tt-filter-person" :aria-label="t('col.assignees')"><option value="">{{ t('filter.assigneeAny') }}</option><option v-for="u in filterPeople" :key="u.id" :value="String(u.id)">{{ personName(u) }}</option></select><select v-if="showRole" v-model="store.filters.by" class="tt-filter-role" :aria-label="t('filter.role')"><option value="">{{ t('filter.roleAssignee') }}</option><option :value="AUTHOR">{{ t('filter.roleAuthor') }}</option></select>
              <input type="search" v-model="store.filters.q" :placeholder="t('filter.search')" :aria-label="t('filter.search')">
            </div>
          </div>
          <div v-if="visible.length || emptyRowText" class="tt-list"><template v-for="row in rows" :key="row.key">
            <TaskBlock v-if="row.kind === 'task'" :task="row.task" :with-board="mine" :done-tab="store.tab === 'done'"
              :depth="row.depth" :last="row.last" :has-kids="row.hasKids" :kids="row.kids" :done="row.done" :expanded="row.expanded" :tail="row.tail" :muted="row.context" :folding="row.folding"/>
            <ContextBlock v-else-if="row.kind === 'context'" :id="row.id" :title="row.title" :done-tab="store.tab === 'done'"/>
          </template><div v-if="emptyRowText" class="tt-block tt-empty-row" :data-kind="emptyKind"><div class="tt-empty-cell"><span class="tt-empty-text">{{ emptyRowText }}</span><a class="tt-action tt-empty-action" href="/" role="button" @click.prevent="emptyAction" @keydown.space.prevent="emptyAction">{{ emptyRowAction }}</a></div></div></div>
          <NewTaskRow v-if="store.tab === 'open' && !asked" phone with-label :board-picker="mine"/>
          <p v-if="emptyText" class="tt-empty">{{ emptyText }}</p>
        </div>
        <div v-if="store.detail" class="tt-msheet"><TaskPanel phone/></div>
      </template>

      <div v-if="store.confirmDelete && store.detail" class="tt-scrim" @click.self="cancelDelete">
        <div class="tt-dialog-dock" @click.self="cancelDelete">
          <div class="tt-dialog" role="dialog" aria-modal="true" aria-labelledby="tt-dialog-text" @keydown.tab="keepFocusInDialog">
            <p v-if="dialogChanged" class="tt-dialog-changed" role="alert">{{ dialogChanged }}</p>
            <p id="tt-dialog-text">{{ dialogText }}</p>
            <p v-if="dialogWaiting" class="tt-dialog-people tt-dialog-waiting">{{ dialogWaiting }}</p>
            <p class="tt-dialog-people">{{ dialogPeople }}</p>
            <ul v-if="dialogLoading" class="tt-dialog-list" aria-busy="true"><li class="tt-muted">{{ t('dialog.loadingSubtasks') }}</li></ul>
            <ul v-else-if="dialogListed.length" class="tt-dialog-list"><li v-for="s in dialogListed" :key="s.id">{{ s.title }}</li><li v-if="dialogMore" class="tt-muted">{{ t('dialog.moreSubtasks', { n: dialogMore }) }}</li></ul>
            <div class="tt-dialog-actions"><button ref="cancel" class="tt-btn-text" type="button" :data-focus-visible="on(cancelRing)" @blur="cancelRing = false" @click="cancelDelete">{{ t('dialog.cancel') }}</button><button type="button" data-destructive :disabled="dialogLoading || dialogSettling" @click="confirmDelete">{{ t('dialog.confirm') }}</button></div>
          </div>
        </div>
      </div>
      <RowMenu v-if="store.rowMenu && store.auth === 'in'" :key="store.rowMenu.seq"/>
      <NameDialog v-if="store.nameDialog && store.me && store.auth === 'in'" :key="store.nameDialog.seq"/>
      <StatusesDialog v-if="store.statusesDialog && store.me && store.auth === 'in'" :key="store.statusesDialog.seq"/>
      <BoardsDialog v-if="store.boardsDialog && store.me && store.auth === 'in'" :key="store.boardsDialog.seq"/>
      <TeamDialog v-if="store.teamDialog && store.me && store.auth === 'in'" :key="store.teamDialog.seq"/>
      <ViewersDialog v-if="store.viewers && store.me && store.auth === 'in'" :key="store.viewers.seq"/>
      <Lightbox v-if="store.lightbox && store.detail && store.auth === 'in'"/>
    </section>
  </main>
  <div class="tt-toast-dock"><div class="tt-toast-stack"><div v-for="toast in toasts" :key="toast.key" class="tt-toast" :data-kind="toast.kind" :data-toast="toast.id" role="status" aria-live="polite" @pointerenter="holdToast($event, toast.id)" @pointerleave="releaseToast($event, toast.id)" @focusin="holdToast($event, toast.id)" @focusout="releaseToast($event, toast.id)"><span class="tt-toast-text">{{ toastText(toast) }}</span><button v-if="toast.undo" class="tt-undo" type="button" @click="undo(toast)">{{ t('toast.undo') }}</button><a v-if="toastOpens(toast)" class="tt-undo" :href="'/?task=' + toast.taskId" @click="openFromToast($event, toast)">{{ t(toast.kind === 'reopened' ? 'toast.show' : 'toast.open') }}</a></div></div></div>
</div>`,
};

createApp(App).mount('#tt-root');
