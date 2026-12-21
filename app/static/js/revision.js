// TT-42: the dashboard's side of safe writes. Pure (no DOM, no Vue), so
// `node --test tests/js/` imports it directly.

// The fields whose PATCH names the revision the person saw (the server answers
// 409 `stale` when the task moved on since): a text they typed over, a status
// they picked on the screen they had.
export const GUARDED = ['title', 'description', 'status'];

// The PATCH body: `fields`, plus `revision` taken from `task` when a guarded
// field is sent. An editor passes the revision it opened with in `fields`
// itself (the poll refreshes the task under an open editor, so the task's
// revision then is newer than the text being edited): that one wins. A
// revision that is not an integer (a server older than TT-42) is never sent.
export function withRevision(fields, task) {
  const body = { ...fields };
  if ('revision' in body) {
    if (!Number.isInteger(body.revision)) delete body.revision;
    return body;
  }
  if (GUARDED.some((key) => key in fields) && task && Number.isInteger(task.revision)) {
    body.revision = task.revision;
  }
  return body;
}

// The page never conflicts with itself. Every content write adds exactly 1 to
// a task's revision, so a revision R + 1 that this page's own write produced
// means nobody else wrote between R and it: an edit made at R may go on at
// R + 1. Found by the smoke: the Undo of a Done re-sent a row restored from a
// snapshot taken before that Done, and a label edit opened while the title's
// save was on its way named the revision before it; both were refused as
// stale by the page's own writes. A colleague's write is never skipped: its
// revision is not one of ours.
const own = new Map(); // task id -> the revisions this page's writes produced

// `basis`: the revision the PATCH was made on (the one it named, or the one on
// the screen). Only an answer at exactly basis + 1 is the page's own write: a
// PATCH that changed nothing answers the task's current revision, which may be
// a colleague's, and a basis + 2 means someone else wrote in between (review
// SF4). An answer that is not provably ours is never noted.
export function noteOwnWrite(task, basis) {
  if (!task || !Number.isInteger(task.id) || !Number.isInteger(task.revision)) return;
  if (!Number.isInteger(basis) || task.revision !== basis + 1) return;
  if (!own.has(task.id)) own.set(task.id, new Set());
  own.get(task.id).add(task.revision);
}

// The revision a PATCH body (patchBody) was made on: its own `revision`, else
// the one on the screen (seenTask); null when unknown.
export function basisOf(body, seen) {
  if (body && Number.isInteger(body.revision)) return body.revision;
  return seen && Number.isInteger(seen.revision) ? seen.revision : null;
}

// The page's PATCHes of one task run one after another (review SF3): a save
// sent while the page's previous write to that task is still on its way would
// name the revision before that write and be refused by the page's own write.
// `run` starts once the previous one settled (whatever its outcome), so its
// body is built after that write's answer was noted.
const turns = new Map(); // task id -> the tail of its queue

export function inTurn(id, run) {
  const before = turns.get(id) || Promise.resolve();
  const turn = before.then(() => run());
  const tail = turn.then(
    () => {},
    () => {},
  );
  turns.set(id, tail);
  tail.then(() => {
    if (turns.get(id) === tail) turns.delete(id);
  });
  return turn;
}

// The revision a reopened editor carries after its save failed (TT-33 B2 keeps
// the person's text). A 409 `stale`: the revision of the task the 409 sent
// back. The person was just told the task changed meanwhile and sees their own
// text again; saving it once more is a deliberate replace, and the text it
// replaces stays readable in the history ("Show previous text"). Keeping the
// old revision instead would refuse every save until a reload. Any other
// failure (network, 5xx): the revision the save named.
export function revisionAfterFailure(err, sent) {
  if (err && err.code === 'stale' && err.task && Number.isInteger(err.task.revision)) return err.task.revision;
  return sent;
}

// TT-54 (the external review's re-assessment): a text save has a generation. Per
// task and field (`${id}:${field}`, the key of store.editDrafts) a counter grows
// at every send. Two saves of one field can be on their way at once (the first
// still pending, the editor reopened, a newer text saved: the PATCHes go in
// turn), and both can fail, in order. Only the newest failure speaks: it
// reopens the editor with the newest text, which is already the kept draft. An
// older one says nothing (its text would cover the newer one, on the screen and
// in the store) and leaves the decision to the newest.
const generations = new Map(); // `${id}:${field}` -> the generation of its newest save

export function sendGeneration(key) {
  const next = (generations.get(key) || 0) + 1;
  generations.set(key, next);
  return next;
}

// Does the failure of the save sent as `generation` of `key` speak (reopen the editor)?
export function failureSpeaks(key, generation) {
  return generations.get(key) === generation;
}

// Idempotency keys for the page's creates (review SF1: a lost answer, then the
// person's second Enter must not make a second task or comment). One key per
// slot (the create row, a parent's subtask row, a task's comment box): a new
// attempt with the SAME body as the slot's last unanswered one reuses its key,
// so the server answers the first create again; another body gets a new key.
// `settleKey` after the server answered (a 2xx, or a 422 for the key itself).
const keys = new Map(); // slot -> { body, key }

export function randomKey(random = (bytes) => globalThis.crypto.getRandomValues(bytes)) {
  const bytes = random(new Uint8Array(12));
  return `web-${Array.from(bytes, (b) => b.toString(16).padStart(2, '0')).join('')}`;
}

export function createKey(slot, body, make = randomKey) {
  const text = JSON.stringify(body);
  const last = keys.get(slot);
  if (last && last.body === text) return last.key;
  const key = make();
  keys.set(slot, { body: text, key });
  return key;
}

export function settleKey(slot) {
  keys.delete(slot);
}

// TT-63 (R2, the peer review's P1): what the delete dialog shows would go with `task`, the
// numbers its DELETE carries (`?expected_subtasks=N&expected_comments=M&expected_files=F`,
// docs/API.md): the task's subtasks, every comment of the family and (TT-20b) every file of
// the family, the task's own and its subtasks' (the server's DeleteImpact counts them so;
// `attachments_count` holds a task's comments' files too). A subtask has no subtasks. Null
// while a parent's pieces are still loading (the dialog's Delete waits for them) or without a task.
export function deleteFamily(task) {
  if (!task) return null;
  const pieces = task.parent_id ? [] : task.subtasks;
  if (!Array.isArray(pieces) && task.subtasks_total > 0) return null;
  const list = Array.isArray(pieces) ? pieces : [];
  const own = Array.isArray(task.comments) ? task.comments.length : task.comments_count || 0;
  const sum = (key) => list.reduce((total, piece) => total + (piece[key] || 0), 0);
  return { subtasks: list.length, comments: own + sum('comments_count'), files: (task.attachments_count || 0) + sum('attachments_count') };
}

// `revision`, moved on through every revision right after it that this page produced.
export function throughOwnWrites(id, revision) {
  const mine = own.get(id);
  let current = revision;
  while (mine && mine.has(current + 1)) current += 1;
  return current;
}

// The task as the person has seen it, for `withRevision`: the newest revision
// among the copies on the screen (the row, the drawer), moved on through the
// page's own writes; null when no copy has one.
export function seenTask(id, ...copies) {
  const revisions = copies.filter((copy) => copy && Number.isInteger(copy.revision)).map((copy) => copy.revision);
  return revisions.length ? { revision: throughOwnWrites(id, Math.max(...revisions)) } : null;
}

// The PATCH body of task `id` (store.js `patchTask`): an editor's own revision
// (in `fields`) moved on through the page's writes, else the revision of the
// copies on the screen for a guarded field (`withRevision`).
export function patchBody(id, fields, ...copies) {
  if (!('revision' in fields)) return withRevision(fields, seenTask(id, ...copies));
  const body = { ...fields };
  if (Number.isInteger(body.revision)) body.revision = throughOwnWrites(id, body.revision);
  else delete body.revision;
  return body;
}

// "Show previous text" in the drawer's history: { line index: the previous
// description } for every `updated` event that kept a non-empty one.
// `countLines(events)` is the number of history lines those events make (the
// drawer's own `activityLines`, which may fold several events into one
// line): an event's line is the last line of the events up to it.
export function previousByLine(events, countLines) {
  const found = {};
  const list = events || [];
  for (let i = 0; i < list.length; i += 1) {
    const payload = list[i] && list[i].payload;
    const text = payload && payload.previous_description;
    if (list[i].type === 'updated' && typeof text === 'string' && text.trim()) {
      found[countLines(list.slice(0, i + 1)) - 1] = text;
    }
  }
  return found;
}
