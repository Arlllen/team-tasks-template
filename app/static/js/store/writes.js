// Writes: PATCH with rollback, the create rows, subtasks (TT-72: a new piece's
// people), comments and files (TT-20b), delete (TT-48: part of store.js).
import { api, ApiError, apiForm, query } from '../api.js';
import { refusedName, sendPrint, serverReason } from '../files.js';
import { DONE, draftAfterCreate, remainingDraft } from '../format.js';
import { hearsText } from '../i18n.js';
import { basisOf, createKey, deleteFamily, inTurn, noteOwnWrite, patchBody, seenTask, settleKey } from '../revision.js';
import { isClosed } from '../statuses.js';
import { isPersonal, MINE, personalShows } from '../views.js';
import { cancelCelebration, celebrate } from './celebrate.js';
import { closeTask } from './drawer.js';
import { noteRefusal } from './files.js';
import { beginWrite, loadBoards, refreshAll, refreshDetail } from './poll.js';
import { boardName, flatIndex, personName, reducedMotion, staysListed, taskFields, userById, visibleTasks } from './rows.js';
import { SAVED_MS, store, t } from './state.js';
import { apiMessage, handleError, showError, showToast } from './toasts.js';
import { prefillMine, setExpanded, subDraft } from './view.js';

// ---------------------------------------------------------------- writes

function localFields(fields) {
  const local = { ...fields };
  delete local.revision; // TT-42: the revision an edit names is the server's to move, never shown early
  if ('assignee_ids' in fields) {
    const ids = fields.assignee_ids || [];
    const known = new Map();
    for (const task of [...store.tasks, store.detail].filter(Boolean)) {
      for (const person of task.assignees || []) known.set(person.id, person);
    }
    local.assignees = ids.map((id) => {
      const user = userById(id) || known.get(id);
      return user ? { id: user.id, name: user.name, username: user.username } : { id, name: `#${id}` };
    });
    delete local.assignee_ids;
  }
  return local;
}

// TT-69 (UX round 3, F8: "nothing tells me the person I mention will get a message"):
// after a comment or a description save, a toast names who hears of it, from the
// server's answer alone (no parsing on the page): the people its `mentions` list who
// were not named before the save (`before`: their ids), the writer left out; a
// teammate who has not opened the bot yet with TT-60's hint (i18n.js `hearsText`).
function toastHears(mentions, before = new Set()) {
  const meId = store.me ? store.me.id : null;
  const people = (mentions || [])
    .filter((person) => person && person.id !== meId && !before.has(person.id))
    .map((person) => ({ name: personName(person), pending: (userById(person.id) || {}).state === 'pending' }));
  const text = hearsText(store.lang, people);
  if (text) showToast({ kind: 'mentioned', text });
}

// One PATCH, optimistic with rollback; then the view and the drawer re-fetch.
// Resolves true when the server took it (the caller flashes "saved", TT-28).
// `keep` (TT-33, B2): the caller keeps the person's text, and the error toast says so;
// `onFail(err)` runs at once when the server refuses (before the re-fetch).
export async function patchTask(id, fields, { keep = false, onFail = null } = {}) {
  const inList = store.tasks.find((task) => task.id === id) || null;
  const inDetail = store.detail && store.detail.id === id ? store.detail : null;
  // TT-33 (F4): a piece changed from its parent's drawer (the pieces list's live status).
  const inPieces = store.detail && Array.isArray(store.detail.subtasks) ? store.detail.subtasks.find((piece) => piece.id === id) || null : null;
  const ghost = store.celebrating[id] ? store.celebrating[id].snapshot : null;
  const base = inList || inDetail || inPieces || ghost;
  // TT-63 (R1, the peer review's P1): the revision the PATCH names comes from every copy of
  // THIS task the page holds, the same chain as `base`: a piece found only in its parent's
  // drawer (not in this list: My tasks with the parent mine and the piece a colleague's) and
  // the celebration's snapshot count too, so the piece's status goes out guarded. Never the
  // parent's revision: each copy is looked up by this task's own id.
  const copies = [inList, inDetail, inPieces, ghost];
  // TT-69 (F8): who the description named before this save (the drawer's copy knows).
  const namedBefore = 'description' in fields ? new Set(((inDetail || inList || {}).mentions || []).map((person) => person.id)) : null;
  const local = localFields(fields);
  const index = flatIndex(id);
  const backups = [inList, inDetail, inPieces].filter(Boolean).map((obj) => {
    const saved = {};
    for (const key of Object.keys(local)) saved[key] = obj[key];
    return { obj, saved };
  });
  for (const { obj } of backups) Object.assign(obj, local);
  const prevStatus = base ? (backups[0] ? backups[0].saved.status : base.status) : null;
  const becameDone = fields.status === DONE && base && prevStatus !== DONE;
  // TT-38b: another status that closes the task (an agent made it so): the row folds
  // quietly with "<status>: <title>" and Undo (celebrate.js `quiet`), no flight.
  const becameClosed = !becameDone && 'status' in fields && Boolean(base) && isClosed(fields.status) && !isClosed(prevStatus);
  if (becameDone || becameClosed) {
    celebrate({ ...base, ...local }, prevStatus, { own: true, index, quiet: becameClosed });
    if (reducedMotion() && store.tab !== 'done' && !staysListed(base)) {
      store.tasks = store.tasks.filter((task) => task.id !== id);
    }
  }
  // Back from Done on the Done tab (TT-28, UX round 1 F9): the row leaves this
  // list, so a toast says where it went and offers to open it. TT-38b: from any status that
  // closes the task to one that does not.
  const reopened = 'status' in fields && !isClosed(fields.status) && base && isClosed(prevStatus) && store.tab === 'done';
  beginWrite();
  let ok = false;
  try {
    // TT-42: a text, title or status edit names the revision it was made on; a 409
    // `stale` rolls back below and says so (apiError.stale). The page's PATCHes of one
    // task go in turn, and only an answer at the revision it was made on + 1 counts
    // as the page's own write (review SF3, SF4).
    const updated = await inTurn(id, async () => {
      const seen = seenTask(id, ...copies);
      const body = patchBody(id, fields, ...copies);
      const answer = await api('PATCH', `/api/tasks/${id}`, body);
      noteOwnWrite(answer, basisOf(body, seen));
      return answer;
    });
    for (const { obj } of backups) Object.assign(obj, taskFields(updated));
    ok = true;
    if (namedBefore) toastHears(updated.mentions, namedBefore);
    // TT-33 (F15): no toast while that task's drawer is open ("while I'm already on that task").
    if (reopened && store.selectedId !== id) showToast({ kind: 'reopened', taskId: id, title: updated.title });
  } catch (err) {
    for (const { obj, saved } of backups) Object.assign(obj, saved);
    if (becameDone || becameClosed) cancelCelebration(id);
    if (err instanceof ApiError && err.status === 404) forgetRecent(id);
    if (keep && err instanceof ApiError && err.code === 'stale') {
      showError('error.staleKept'); // TT-42: the editor comes back on the new version (revisionAfterFailure)
    } else if (keep && !(err instanceof ApiError && err.status === 401)) {
      const message = err instanceof ApiError && err.code === 'network' ? t('stale.offline') : apiMessage(err);
      showError('error.saveKept', { message });
    } else {
      handleError(err, 'error.save');
    }
    if (onFail) onFail(err);
  } finally {
    store.pending -= 1;
  }
  // The open drawer re-reads too, whatever changed (a piece's new status is its parent's n/m).
  await refreshAll({ taskId: store.selectedId });
  return ok;
}

// A "saved" flash (TT-28, F9): `flags[field]` is set for SAVED_MS, off for a
// tick first so a second save of the same field flashes again.
export function flashSaved(flags, field) {
  flags[field] = false;
  window.Vue.nextTick(() => {
    flags[field] = true;
    window.setTimeout(() => {
      if (flags[field] === true) flags[field] = false;
    }, SAVED_MS);
  });
}

// TT-54: a create row's draft as it went out, for draftAfterCreate once the answer is back.
function sentDraft(draft) {
  return { title: draft.title, assignees: [...draft.assignees], deadline: draft.deadline, label: draft.label };
}

// The row after the 201 (TT-54, the external review's re-assessment): only what
// was sent leaves (format.js `draftAfterCreate`); what was typed or picked while
// it saved stays, the row is never locked. The create row's people at rest come
// back (the automatic "me" on My tasks) only when its people were emptied.
// TT-72: an "Add subtask" row (`parentId`) compares its people as it shows them,
// the pre-fill included, and once what was sent left they are the pre-fill again:
// the next piece starts with the person adding it too.
function keepTyped(draft, sent, parentId = null) {
  if (parentId !== null) {
    const next = draftAfterCreate({ ...draft, assignees: piecePeople(parentId, draft) }, sent);
    if ('assignees' in next) restPiecePeople(draft);
    delete next.assignees;
    Object.assign(draft, next);
    return;
  }
  const next = draftAfterCreate(draft, sent);
  Object.assign(draft, next);
  if ('assignees' in next) draft.autoMine = false;
  prefillMine();
}

// The create row's people at rest: nobody on a board, the automatic "me" on
// My tasks. Escape on the Assign cell puts them back (review of TT-25, S3).
// An "Add subtask" row's people are TT-72's (`piecePeople`, `dropPiecePeople`).
export function newPeopleAtRest(draft = store.newTask) {
  return draft.autoMine || (!draft.assignees.length && !(store.board === MINE && store.me));
}

export function resetNewPeople(draft = store.newTask) {
  draft.assignees = [];
  draft.autoMine = false;
  prefillMine();
}

// ---------------------------------------------------------------- a new piece's people (TT-72)

// Who a new piece under `parent` starts with (TT-72; owner, 2026-09-25 ~17:30, UX round 3 F15:
// a teammate put themselves on each of three new pieces by hand): the person adding it when they are on
// the parent - among its assignees, or its creator - and nobody otherwise. Pure: `parent` as the
// list or the drawer holds it (`creator` may be null), `meId` the person adding. The bot's /new
// and the CLI's `add --parent` name their people themselves; a top-level task's row is untouched.
export function piecePrefill(parent, meId) {
  if (!parent || meId === null || meId === undefined) return [];
  const assignee = (parent.assignees || []).some((person) => Boolean(person) && person.id === meId);
  const creator = Boolean(parent.creator) && parent.creator.id === meId;
  return assignee || creator ? [meId] : [];
}

// A pick in a piece row's people picker (pure; `people` what the row shows, `prefilled` whether
// that is still its pre-fill): a pick of someone the row shows takes them off; a pick of anyone
// else joins them, except the first pick over the pre-fill, which replaces it.
export function piecePick(people, id, prefilled) {
  if (people.includes(id)) return people.filter((item) => item !== id);
  return prefilled ? [id] : [...people, id];
}

// The parent a piece row adds under, as this page holds it: the open task, else its list row.
function pieceParent(parentId) {
  if (store.detail && store.detail.id === parentId) return store.detail;
  return store.tasks.find((task) => task.id === parentId) || null;
}

// A piece row's people (TT-72). `slot` is the row's own state `{ assignees, picked }`: the nested
// row's draft (`subDraft`), the drawer's entry (`pieceSlot`, none before a pick). Until a pick the
// row shows, and a create sends, the pre-fill, which follows the parent as the page re-reads it;
// after one, what was picked.
export function piecePeople(parentId, slot) {
  if (slot && slot.picked) return slot.assignees;
  return piecePrefill(pieceParent(parentId), store.me ? store.me.id : null);
}

// The drawer's "Add subtask" people per parent, made on the first pick (store.piecePeople).
export function pieceSlot(parentId) {
  if (!store.piecePeople[parentId]) store.piecePeople[parentId] = { assignees: [], picked: false };
  return store.piecePeople[parentId];
}

export function pickPiecePerson(parentId, slot, id) {
  slot.assignees = piecePick(piecePeople(parentId, slot), id, !slot.picked);
  slot.picked = true;
}

// Escape on a piece row's people drops them as it drops any pick, the pre-fill too: nobody,
// until the row's next create puts the pre-fill back.
export function dropPiecePeople(slot) {
  slot.assignees = [];
  slot.picked = true;
}

function restPiecePeople(slot) {
  slot.assignees = [];
  slot.picked = false;
}

// A task created in this view stays at the bottom (above the create row) until
// the view changes; an id is pinned once. A deleted task leaves the list, so a
// new task that gets its id back from SQLite is never listed twice (review of
// TT-25, MF2).
function pinRecent(id) {
  if (!store.recent.includes(id)) store.recent.push(id);
}

function forgetRecent(id) {
  store.recent = store.recent.filter((item) => item !== id);
}

// Does the view the task was created in list it? (The create row exists on
// Open only; My tasks lists a new task only when I am on it.)
function viewShows(task) {
  if (isPersonal(store.board)) return personalShows(store.board, task, store.me ? store.me.id : null);
  return store.board === task.board;
}

// One POST. The new task then sits at the bottom of the list, just above the
// create row, which keeps the focus for the next one: that row is the
// confirmation, so no toast. When this view cannot list it (My tasks without
// me among the assignees) the page STAYS on My tasks (TT-33, UX round 2 F2:
// it used to jump to the task's board) and a toast "Created #N title on
// <board>" with Open says where it went (Open opens the drawer over My tasks,
// a history step); "Created #N title" shows when the view lists it but a
// filter hides the row (review of TT-25, S2).
export async function createTask() {
  const draft = store.newTask;
  const board = !isPersonal(store.board) ? store.board : draft.board;
  const title = draft.title.trim();
  if (!title) {
    showError('error.titleRequired');
    return false;
  }
  if (!board) {
    showError('error.boardRequired');
    return false;
  }
  const body = { board, title };
  if (draft.assignees.length) body.assignee_ids = [...draft.assignees];
  if (draft.deadline) body.deadline = draft.deadline;
  if (draft.label.trim()) body.label = draft.label.trim();
  const sent = sentDraft(draft);
  beginWrite();
  let created = null;
  try {
    created = await keyedCreate('task', '/api/tasks', body);
    keepTyped(draft, sent); // the board choice stays; a menu opened meanwhile stays open (TT-54 review MF1)
  } catch (err) {
    handleError(err, 'error.save');
  } finally {
    store.pending -= 1;
  }
  if (!created) return false;
  const toast = { kind: 'created', taskId: created.id, title: created.title };
  if (viewShows(created)) {
    pinRecent(created.id);
    await refreshAll();
    if (!visibleTasks().some((task) => task.id === created.id)) showToast(toast);
  } else {
    showToast({ ...toast, board: boardName(created.board) });
    loadBoards().catch(() => {});
  }
  return true;
}

// One POST with `parent_id` (TT-17): the "Add subtask" row under an expanded
// parent, or the input at the end of the parent's drawer. The board is the
// parent's (the server inherits it); the new subtask lands at the bottom of
// its parent's list, which is expanded so the row is seen. No toast in any
// case (review of TT-17, MF2): the parent's count and the drawer's list of
// pieces confirm it. Both inputs exist only for an open parent on an Open tab
// (owner, 2026-09-24: no task creation on the Done tab, period); this refuses
// the Done tab as well. `title` and `people` come from the drawer's row; the
// nested row uses its draft (people, date, label too). TT-72: the people are the
// row's as it shows them, the person adding it pre-filled while they are on the
// parent (`piecePeople`).
export async function createSubtask(parentId, title = null, people = null) {
  if (store.tab !== 'open') return false;
  const draft = subDraft(parentId);
  const text = (title === null ? draft.title : title).trim();
  if (!text) {
    showError('error.titleRequired');
    return false;
  }
  const who = [...(title === null ? piecePeople(parentId, draft) : people || [])];
  const body = { parent_id: parentId, title: text };
  if (who.length) body.assignee_ids = who;
  if (title === null) {
    if (draft.deadline) body.deadline = draft.deadline;
    if (draft.label.trim()) body.label = draft.label.trim();
  }
  const sent = sentDraft({ ...draft, assignees: who });
  beginWrite();
  let created = null;
  try {
    created = await keyedCreate(`sub:${parentId}`, '/api/tasks', body);
    if (title === null) keepTyped(draft, sent, parentId); // a menu opened meanwhile stays open (TT-54 review MF1)
  } catch (err) {
    handleError(err, 'error.save');
  } finally {
    store.pending -= 1;
  }
  if (!created) return false;
  if (!isPersonal(store.board) && store.board === created.board) setExpanded(parentId, true);
  pinRecent(created.id);
  await refreshAll({ taskId: store.selectedId });
  return true;
}

// TT-63 (R3, reproduced on prod: a text typed in #10's "Add subtask" was in #15's field,
// and Enter would have made it #15's piece): the drawer's "Add subtask" text lives per
// parent, as the comment drafts do, so A -> B -> A keeps two texts. The send names the
// parent it was typed under and, once created, takes only what it sent from THAT parent's
// text (format.js `remainingDraft`), whatever drawer is open by then.
export function pieceDraft(parentId) {
  return store.pieceDrafts[parentId] || '';
}

export function setPieceDraft(parentId, text) {
  if (text) store.pieceDrafts[parentId] = text;
  else delete store.pieceDrafts[parentId];
}

// TT-72: the drawer's row sends its people as it shows them (the pre-fill until a pick); once
// created they go back to the pre-fill while they are still what was sent.
export async function addPieceDraft(parentId) {
  const sent = pieceDraft(parentId);
  if (!sent.trim()) return false;
  const people = [...piecePeople(parentId, store.piecePeople[parentId])];
  const ok = await createSubtask(parentId, sent, people);
  if (ok) {
    setPieceDraft(parentId, remainingDraft(pieceDraft(parentId), sent));
    const now = piecePeople(parentId, store.piecePeople[parentId]);
    if (now.length === people.length && now.every((id, i) => id === people[i])) delete store.piecePeople[parentId];
  }
  return ok;
}

// A create with an Idempotency-Key (TT-42 review SF1): the person's second try
// of the same thing after a lost answer (the draft is kept on a failure)
// carries the same key, so the server answers the first create again instead
// of making a second one. The key is dropped once the server answered it.
// TT-20b: `form` sends a multipart body instead; `body` is then the send's print
// (files.js `sendPrint`), what the key is chosen by.
async function keyedCreate(slot, path, body, form = null) {
  const key = createKey(slot, body);
  try {
    const headers = { 'Idempotency-Key': key };
    const created = form ? await apiForm('POST', path, form, headers) : await api('POST', path, body, headers);
    settleKey(slot);
    return created;
  } catch (err) {
    if (err instanceof ApiError && err.code === 'idempotency_mismatch') settleKey(slot);
    throw err;
  }
}

// TT-20b: the multipart body of a comment with files or of a task's files (docs/API.md,
// Files): the text as `body` (a comment's, empty for files alone), each file a `files` part.
function filesForm(text, files) {
  const form = new FormData();
  if (text !== null) form.append('body', text);
  for (const file of files) form.append('files', file, file.name);
  return form;
}

// TT-69 (F9), TT-20b: the row's bubble and paperclip follow an own write at once (the drawer's
// counts come with its re-read; the list's with the next poll, which says the same).
function bumpRow(id, { comments = 0, files = 0 }) {
  const row = store.tasks.find((task) => task.id === id);
  if (!row) return;
  if (comments) row.comments_count = (Number(row.comments_count) || 0) + comments;
  if (files) row.attachments_count = Math.max(0, (Number(row.attachments_count) || 0) + files);
}

// A comment: its text and (TT-20b) the comment box's files, the text optional with a file;
// multipart under the same key slot as a text alone. A refusal of the files (400 / 413 / 507)
// is said in the tray, naming the file (store/files.js `noteRefusal`), not in a toast.
export async function addComment(id, body, files = []) {
  const text = body.trim();
  const list = files || [];
  if (!text && !list.length) return false;
  beginWrite();
  let ok = false;
  try {
    const path = `/api/tasks/${id}/comments`;
    const slot = `comment:${id}`;
    const created = list.length ? await keyedCreate(slot, path, sendPrint(text, list), filesForm(text, list)) : await keyedCreate(slot, path, { body: text });
    ok = true;
    toastHears(created && created.mentions); // TT-69 (F8): a new comment named nobody before
    bumpRow(id, { comments: 1, files: list.length });
  } catch (err) {
    const reason = list.length ? serverReason(err) : null;
    if (reason) noteRefusal(id, err, list, reason);
    else handleError(err, 'error.save');
  } finally {
    store.pending -= 1;
  }
  await refreshDetail(id);
  return ok;
}

// TT-20b: files on the task itself (a picture pasted into the description): one POST; the
// answer's files, or null after a refusal or a lost connection (a toast names the file and why)
// or another failure. The same bytes already on the task answer that file (`existing`), not
// counted twice.
export async function attachFiles(id, files) {
  const list = files || [];
  if (!list.length) return null;
  store.uploading[id] = (store.uploading[id] || 0) + list.length;
  beginWrite();
  let added = null;
  try {
    const answer = await keyedCreate(`files:${id}`, `/api/tasks/${id}/attachments`, sendPrint('', list), filesForm(null, list));
    added = (answer && answer.attachments) || [];
    bumpRow(id, { files: added.filter((file) => !file.existing).length });
  } catch (err) {
    const reason = serverReason(err);
    const offline = err instanceof ApiError && err.code === 'network';
    if (reason || offline) showError('files.notAttached', { line: refusalLine(err, list, reason) });
    else handleError(err, 'error.save');
  } finally {
    store.pending -= 1;
    store.uploading[id] -= list.length;
    if (store.uploading[id] <= 0) delete store.uploading[id];
  }
  await refreshDetail(id);
  return added;
}

// "shot.png: over 15 MB: ..." in the person's language (a task-level upload's toast); with no
// reason (the connection lost) every file is named with the network's words: none of them went.
function refusalLine(err, files, reason) {
  const names = files.map((file) => file.name);
  if (!reason) return t('files.line', { name: names.join(', '), reason: t('error.network') });
  const name = refusedName(err && err.message, names) || (names.length === 1 ? names[0] : '');
  const why = t(`files.refused.${reason}`);
  return name ? t('files.line', { name, reason: why }) : why;
}

// TT-20b: a file's x after its one confirm (anyone active may delete a file, docs/API.md
// Files): one DELETE, then the task read again; a file already gone just leaves the screen.
export async function deleteAttachment(taskId, fileId) {
  beginWrite();
  let ok = false;
  try {
    await api('DELETE', `/api/attachments/${fileId}`);
    ok = true;
    bumpRow(taskId, { files: -1 });
  } catch (err) {
    if (!(err instanceof ApiError && err.status === 404)) handleError(err, 'error.save');
  } finally {
    store.pending -= 1;
  }
  await refreshDetail(taskId);
  return ok;
}

// The dialog's Delete. TT-63 (R2, the peer review's P1): the DELETE carries what the
// dialog showed would go (revision.js `deleteFamily`; after a refusal, the numbers the
// dialog says now), so a subtask or a comment a colleague added meanwhile stops it: 409
// `confirm_stale`, nothing deleted. The dialog then stays, says what would go now
// (store.deleteStale, app.js), re-reads the task so it lists the pieces as they are, and
// asks again with the focus on Cancel (app.js); its next Delete sends the new numbers.
// TT-63 review MF1: a mouse does not follow the focus, so the tail of a double click (or an
// impatient second click) would land on Delete again and confirm a family nobody read. So
// a click that is the second of a double click (`clicks`, the event's `detail`, > 1) does
// nothing, a click while this task's DELETE is on its way does nothing, and the second
// ask's Delete does nothing for ASK_AGAIN_MS after it appeared (app.js disables the button
// for that beat: `deleteStale.ready`).
export const ASK_AGAIN_MS = 800;
let deleting = null; // the task whose DELETE is on its way

export async function deleteTask({ clicks = 1 } = {}) {
  const id = store.selectedId;
  if (!id || clicks > 1 || deleting === id) return;
  const title = store.detail ? store.detail.title : '';
  const stale = store.deleteStale && store.deleteStale.id === id ? store.deleteStale : null;
  if (stale && Date.now() - stale.at < ASK_AGAIN_MS) return;
  const shown = stale ? stale.family : deleteFamily(store.detail);
  const numbers = shown ? query({ expected_subtasks: shown.subtasks, expected_comments: shown.comments, expected_files: shown.files }) : '';
  beginWrite();
  deleting = id;
  let askAgain = false;
  try {
    await api('DELETE', `/api/tasks/${id}${numbers}`);
    forgetRecent(id);
    store.deleteStale = null;
    store.confirmDelete = false;
    closeTask();
    showToast({ kind: 'deleted', taskId: id, title }); // TT-28 (F9): the row leaves, the toast says so
  } catch (err) {
    const goes = err instanceof ApiError && err.code === 'confirm_stale' ? err.goesWithIt : null;
    if (goes && store.selectedId === id && store.confirmDelete) {
      const at = Date.now();
      store.deleteStale = { id, family: { subtasks: goes.subtasks, comments: goes.comments, files: Number(goes.files) || 0 }, at, ready: false };
      window.setTimeout(() => {
        if (store.deleteStale && store.deleteStale.at === at) store.deleteStale.ready = true;
      }, ASK_AGAIN_MS);
      askAgain = true;
    } else {
      store.deleteStale = null;
      store.confirmDelete = false;
      if (err instanceof ApiError && err.status === 404) forgetRecent(id);
      handleError(err, 'error.save'); // TT-55: no 403 on a delete any more (anyone may)
    }
  } finally {
    deleting = null;
    store.pending -= 1;
  }
  await refreshAll(askAgain ? { taskId: id } : {});
}

export { forgetRecent };
