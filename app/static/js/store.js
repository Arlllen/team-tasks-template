// State and actions of the dashboard. Components read `store` and call the
// exported actions; every write is exactly one API call (docs/API.md), made
// optimistic with rollback, followed by a re-fetch of the current view.
// TT-48: the code lives in store/ by concern (docs/ARCHITECTURE.md, Front
// modules); this file re-exports it, so every import of store.js holds. The
// agent kit's download stays here (tests/test_web_kit_token.py reads this file
// for its endpoint).
import { ApiError, apiFile } from './api.js';
import { retryAfterText } from './i18n.js';
import { dispositionName } from './prefs.js';
import { store } from './store/state.js';
import { handleError, showToast } from './store/toasts.js';

export { APP_NAME, ASKED, BOT_LOGIN_URL, MINE, REFLOW_PX, SESSION_DAYS, store, t } from './store/state.js';
export { activeSort, boardName, boardOf, clearFilters, clearPerson, clearSearch, clearStatus, cssMs, filterBy, filterOptions, filtersActive, isAsked, isMine, overdueCount, ownTasks, personById, personName, reducedMotion, searchHasHits, shownCount, shownSplit, userById, visibleRows, visibleTasks } from './store/rows.js';
export { dismissToast, holdToast, releaseToast, showError, showToast } from './store/toasts.js';
export { celebrate, clearCelebrations, launchFly, toastRemoved, undoDone, undoRemoved } from './store/celebrate.js';
export { loadTasks, refreshDetail } from './store/poll.js';
export { canReorder, cycleSort, DEFAULT_SORT, isExpanded, moveByKey, moveTask, reorderableIds, resetSort, selectBoard, selectTab, setExpanded, subDraft, toggleExpanded } from './store/view.js';
export { closeTask, openTask } from './store/drawer.js';
export { addComment, addPieceDraft, attachFiles, createSubtask, createTask, deleteAttachment, deleteTask, dropPiecePeople, flashSaved, newPeopleAtRest, patchTask, pickPiecePerson, pieceDraft, piecePeople, pieceSlot, resetNewPeople, setPieceDraft } from './store/writes.js';
export { addToTray, askBeforeSend, clearSent, closeLightbox, dismissAsk, dropNote, holdUpload, openLightbox, removeFromTray, showTray, takeUpload, trayFiles, trayOf } from './store/files.js';
export { init, lastInputPointer, logout, rememberIntended, setLang } from './store/session.js';
export { drawerLimits, drawerPx, drawerReflows, fitTable, resetCols, resetDrawerWidth, saveCols, saveDrawerWidth, setColWidth, setDrawerWidth, setTextStep, showAuthor } from './store/layout.js';
export { chooseWeek, closeLoad, load, loadMenuOpen, refreshLoad, releaseLoad, shownMonday, stepWeek, toggleLoad } from './store/load.js';
export { closeNameDialog, nameError, openNameDialog, saveName, setNotifyMode, setNotifyOutlets } from './store/me.js';
export { addBoard, addFirstBoard, boardError, closeBoardsDialog, deleteBoard, moveBoard, openBoardsDialog, renameBoard, setBoardLoad } from './store/boards.js';
export { closeTeamDialog, openTeamDialog, saveTeam, teamError } from './store/team.js';
export { addStatus, closeStatusesDialog, deleteStatus, openStatusesDialog, renameStatus, statusError } from './store/statuses.js';
export { closeRowMenu, copyTaskLink, focusAfterLeave, focusRow, openComments, openFiles, openRowMenu, startSubtask, stopAdding, taskLink } from './store/menu.js';

// ---------------------------------------------------------------- TT-31: the agent kit

// The kit zip through the session (`GET /api/agent-kit`, the bot's /agents):
// fetched, then handed to the browser as a download under the server's own
// file name; a failure is a toast in the person's language. Since TT-41 the zip
// carries a fresh key of the person's (the server mints it: the website's five
// an hour), so a 429 is the error toast with the wait the server's Retry-After
// names, in minutes and in the person's language (TT-31's token toast).
export async function downloadKit() {
  let file;
  try {
    file = await apiFile('/api/agent-kit');
  } catch (err) {
    if (err instanceof ApiError && err.status === 429) showToast({ kind: 'error', text: retryAfterText(store.lang, err.retryAfter) });
    else handleError(err, 'error.kit');
    return;
  }
  const url = URL.createObjectURL(file.blob);
  const link = document.createElement('a');
  link.href = url;
  link.download = dispositionName(file.disposition) || 'team-tasks-agent-kit.zip';
  link.hidden = true;
  document.body.append(link);
  link.click();
  link.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 60000);
}
