// tasks CLI: the writing commands: add, update, done, delete, comment.

import { readFileSync } from 'node:fs';

import { checkKey, createOnce, errorJson, expectObject, request, SHAPES } from './api.mjs';
import { oneStdin, parseAssignees, parseBlockedBy, parseId, readDescription, readLine, readText, resolveAssignees } from './args.mjs';
import { postCommentFiles } from './commands_files.mjs';
import { readParent } from './commands_read.mjs';
import { parseDeadline } from './dates.mjs';
import { ApiError, UsageError } from './errors.mjs';
import { commentCount, filesText, formatTask, isSubtask, mentionsText, out, parentRef, printJson, subtaskCount } from './format.mjs';

// The flags of add and update that read a file, "-" for stdin: one of them at most.
const STDIN_FLAGS = ['title-file', 'description-file'];

async function cmdAdd(ctx) {
  const v = ctx.values;
  oneStdin(v, STDIN_FLAGS);
  const title = readLine(ctx.args[0], v['title-file'], 'TITLE', '--title-file');
  if (title === undefined) throw new UsageError('add needs TITLE, or --title-file PATH: tasks add "Title" --board SLUG');
  const parentId = v.parent === undefined ? null : parseId(v.parent);
  if (parentId === null && (v.board === undefined || v.board.trim() === '')) {
    throw new UsageError('add needs --board SLUG; pick a board: run "tasks boards"');
  }
  if (parentId !== null && v.board !== undefined && v.board.trim() === '') {
    throw new UsageError('--board needs a board slug - run "tasks boards" (a subtask may leave it out)');
  }
  // A subtask inherits its parent's board, so the body carries no board.
  const body = parentId === null ? { board: v.board, title } : { parent_id: parentId, title };
  const description = readDescription(v);
  if (description !== undefined) body.description = description;
  if (v.status !== undefined) body.status = v.status;
  if (v.deadline !== undefined) body.deadline = parseDeadline(v.deadline);
  if (v.label !== undefined) body.label = v.label;
  if (v['blocked-by'] !== undefined) body.blocked_by = parseBlockedBy(v['blocked-by']); // TT-77
  const assignees = v.assignee === undefined ? undefined : parseAssignees(v.assignee);
  if (v['idempotency-key'] !== undefined) checkKey(v['idempotency-key']);
  const cfg = ctx.config();
  // A --board next to --parent must be the parent's: checked here, before the POST.
  if (parentId !== null && v.board !== undefined) await readParent(cfg, parentId, v.board);
  if (assignees !== undefined) body.assignee_ids = await resolveAssignees(ctx, assignees);
  const task = expectObject(await createOnce(ctx, cfg, '/api/tasks', body), SHAPES.task, 'POST /api/tasks');
  if (ctx.json) return printJson(task);
  const of = isSubtask(task) ? ` (subtask of ${parentRef(task)})` : '';
  out(`created task #${task.id}${of}\n${taskLink(cfg, task.id)}\n${formatTask(task)}`);
}

const UPDATE_FLAGS = ['title', 'title-file', 'description', 'description-file', 'status', 'assignee', 'deadline', 'label', 'blocked-by', 'parent'];

async function cmdUpdate(ctx) {
  const v = ctx.values;
  if (v.batch !== undefined) return updateBatch(ctx);
  if (ctx.args.length === 0) throw new UsageError(`update expects ID [ID...] or --batch FILE - usage: tasks update ID [ID...] ...`);
  const ids = ctx.args.map(parseId);
  if (!UPDATE_FLAGS.some((f) => v[f] !== undefined)) {
    throw new UsageError(`nothing to update - give at least one of ${UPDATE_FLAGS.map((f) => `--${f}`).join(', ')}`);
  }
  if (v.revision !== undefined && v['if-unchanged']) {
    throw new UsageError('use either --revision N (the revision you read) or --if-unchanged, not both');
  }
  // TT-79b: several IDs get the same change; a revision is one task's
  const twice = ids.find((id, i) => ids.indexOf(id) !== i);
  if (twice !== undefined) throw new UsageError(`task #${twice} is named twice: give each ID once`);
  if (ids.length > 1 && v.revision !== undefined) {
    throw new UsageError('--revision N is one task\'s: with several IDs use --if-unchanged, or --batch FILE with a revision per task');
  }
  const revision = v.revision === undefined ? undefined : parseRevision(v.revision);
  const body = {};
  oneStdin(v, STDIN_FLAGS);
  const title = readLine(v.title, v['title-file'], '--title', '--title-file');
  if (title !== undefined) body.title = title;
  const description = readDescription(v);
  // Only the inline flag value "none" clears; a file that holds "none" is text.
  if (description !== undefined) body.description = v.description === 'none' ? null : description;
  if (v.status !== undefined) body.status = v.status;
  if (v.deadline !== undefined) body.deadline = parseDeadline(v.deadline, { none: true });
  if (v.label !== undefined) body.label = v.label === 'none' ? null : v.label;
  // TT-77: the whole list of the tasks to finish first; "none" sends [] and clears it
  if (v['blocked-by'] !== undefined) body.blocked_by = parseBlockedBy(v['blocked-by']);
  // --parent ID makes the task a subtask of that top-level task of its board; "none"
  // sends null and makes it top-level (the server checks the move, bad_parent).
  if (v.parent !== undefined) body.parent_id = v.parent.trim() === 'none' ? null : parseId(v.parent);
  const assignees = v.assignee === undefined ? undefined : parseAssignees(v.assignee);
  const cfg = ctx.config();
  // The list sent REPLACES the current one; "none" sends [] and clears it.
  if (assignees !== undefined) body.assignee_ids = await resolveAssignees(ctx, assignees);
  // TT-42: the revision read earlier (--revision) or now (--if-unchanged): the
  // server refuses the change with `stale` if the task moved on since.
  if (revision !== undefined) body.revision = revision;
  if (ids.length === 1) {
    if (v['if-unchanged']) body.revision = await currentRevision(cfg, ids[0]);
    return patchAndPrint(ctx, cfg, ids[0], body);
  }
  const results = [];
  for (const id of ids) {
    results.push(await patchOne(cfg, id, body, v['if-unchanged'] === true));
  }
  report(ctx, cfg, results);
}

// TT-79b: one PATCH of several (`update ID ID...`, `--batch`): its task, or the error it
// met (a refusal never stops the others); `ifUnchanged` reads the task's revision first.
async function patchOne(cfg, id, fields, ifUnchanged = false) {
  try {
    const body = { ...fields };
    if (ifUnchanged) body.revision = await currentRevision(cfg, id);
    const path = `/api/tasks/${id}`;
    const task = expectObject(await request(cfg, 'PATCH', path, { body }), SHAPES.task, `PATCH ${path}`);
    return { id, ok: true, task };
  } catch (err) {
    if (err instanceof UsageError) throw err;
    return { id, ok: false, err };
  }
}

// One line per task (ok / stale / error), in order; --json: {"results": [...]}, each
// {"id", "ok": true, "task"} or {"id", ...the JSON error}. Exit 1 when one failed.
function report(ctx, cfg, results) {
  if (ctx.json) {
    printJson({ results: results.map((r) => (r.ok ? { id: r.id, ok: true, task: r.task } : { id: r.id, ...errorJson(r.err) })) });
  } else {
    const lines = results.map((r) => {
      if (r.ok) return `ok #${r.id} revision ${r.task.revision} ${taskLink(cfg, r.id)}`;
      const e = errorJson(r.err);
      return e.code === 'stale' ? `stale #${r.id}: ${e.message}` : `error #${r.id}: ${e.code}: ${e.message}`;
    });
    out(lines.join('\n'));
  }
  const failed = results.filter((r) => !r.ok).length;
  if (failed > 0) {
    throw new ApiError('not_all_updated', `${failed} of ${results.length} tasks not updated (their lines above)`);
  }
}

// TT-79b: `update --batch FILE`: a JSON list of {"id", "revision"?, fields}, the fields as
// update_tasks names them (null clears; [] empties a list). The whole file is checked
// before anything is sent, the names resolved once; then one PATCH per item, in order.
const BATCH_KEYS = ['id', 'revision', 'title', 'description', 'status', 'assignees', 'deadline', 'label', 'parent_id', 'blocked_by'];
const BATCH_SHAPE = '{"id", "revision"?, and title, description, status, assignees, deadline, label, parent_id or blocked_by}';

async function updateBatch(ctx) {
  const v = ctx.values;
  if (ctx.args.length > 0) throw new UsageError('--batch FILE names the tasks itself: no ID beside it');
  const beside = [...UPDATE_FLAGS, 'revision', 'if-unchanged'].find((f) => v[f] !== undefined);
  if (beside !== undefined) throw new UsageError(`--batch FILE carries the fields: no --${beside} beside it`);
  const items = readBatch(v.batch);
  const cfg = ctx.config();
  for (const item of items) {
    if (item.assignees !== undefined) item.body.assignee_ids = await resolveAssignees(ctx, item.assignees);
  }
  const results = [];
  for (const item of items) results.push(await patchOne(cfg, item.id, item.body));
  report(ctx, cfg, results);
}

function readBatch(file) {
  let text;
  try {
    text = readFileSync(file === '-' ? 0 : file, 'utf8');
  } catch (err) {
    throw new UsageError(`cannot read batch file "${file}": ${err.message}`);
  }
  let data;
  try {
    data = JSON.parse(text.replace(/^﻿/, ''));
  } catch (err) {
    throw new UsageError(`--batch ${file} is not JSON: ${err.message}`);
  }
  if (!Array.isArray(data) || data.length === 0) {
    throw new UsageError(`--batch ${file} must be a JSON list, one ${BATCH_SHAPE} per task`);
  }
  const seen = new Map();
  return data.map((item, index) => {
    const where = `--batch item ${index + 1}`;
    const refuse = (why) => new UsageError(`${where}: ${why}`);
    if (item === null || typeof item !== 'object' || Array.isArray(item)) throw refuse(`not an object ${BATCH_SHAPE}`);
    const unknown = Object.keys(item).find((key) => !BATCH_KEYS.includes(key));
    if (unknown !== undefined) throw refuse(`"${unknown}" is not a field; the fields: ${BATCH_KEYS.join(', ')}`);
    if (item.id === undefined) throw refuse('"id" is required');
    const id = inItem(where, () => parseId(item.id));
    if (seen.has(id)) throw refuse(`task #${id} is item ${seen.get(id)} too: each task once`);
    seen.set(id, index + 1);
    const body = {};
    for (const key of ['title', 'status']) {
      if (key in item && typeof item[key] !== 'string') throw refuse(`"${key}" must be a string`);
      if (key in item) body[key] = item[key];
    }
    for (const key of ['description', 'label']) {
      if (key in item && item[key] !== null && typeof item[key] !== 'string') throw refuse(`"${key}" must be a string or null`);
      if (key in item) body[key] = item[key];
    }
    if ('deadline' in item) {
      if (item.deadline !== null && typeof item.deadline !== 'string') throw refuse('"deadline" must be a date or null');
      body.deadline = item.deadline === null ? null : inItem(where, () => parseDeadline(item.deadline));
    }
    if ('parent_id' in item) {
      // null makes the task top-level; an ID a subtask of that task
      body.parent_id = item.parent_id === null ? null : inItem(where, () => parseId(item.parent_id));
    }
    if ('blocked_by' in item) {
      if (!Array.isArray(item.blocked_by)) throw refuse('"blocked_by" must be a list of task IDs ([] clears it)');
      body.blocked_by = [...new Set(item.blocked_by.map((ref) => inItem(where, () => parseId(ref))))];
    }
    let assignees;
    if ('assignees' in item) {
      const listed = item.assignees;
      if (!Array.isArray(listed) || !listed.every((who) => (typeof who === 'string' && who.trim() !== '') || Number.isSafeInteger(who))) {
        throw refuse('"assignees" must be a list of WHO (@username, a user id, me or a name; [] clears it)');
      }
      assignees = listed.map((who) => (typeof who === 'string' && /^[0-9]+$/.test(who.trim()) ? Number(who.trim()) : who));
      assignees = assignees.map((who) => (typeof who === 'string' ? who.trim() : who));
    }
    if (Object.keys(body).length === 0 && assignees === undefined) {
      throw refuse(`nothing to change: give one of ${BATCH_KEYS.slice(2).join(', ')}`);
    }
    if ('revision' in item) body.revision = inItem(where, () => parseRevision(String(item.revision)));
    return { id, body, assignees };
  });
}

// A usage error met inside a --batch item, named by the item.
function inItem(where, fn) {
  try {
    return fn();
  } catch (err) {
    if (err instanceof UsageError) throw new UsageError(`${where}: ${err.message}`);
    throw err;
  }
}

function parseRevision(raw) {
  if (!/^[1-9][0-9]*$/.test(raw) || !Number.isSafeInteger(Number(raw))) {
    throw new UsageError(`--revision must be the revision you read (a positive integer, "tasks show ID" prints it), got "${raw}"`);
  }
  return Number(raw);
}

async function currentRevision(cfg, id) {
  const path = `/api/tasks/${id}`;
  const task = expectObject(await request(cfg, 'GET', path), SHAPES.task, `GET ${path}`);
  if (!Number.isInteger(task.revision)) {
    throw new ApiError('bad_response', `GET ${path} carries no revision: the server predates --if-unchanged`);
  }
  return task.revision;
}

async function cmdDone(ctx) {
  const id = parseId(ctx.args[0]);
  await patchAndPrint(ctx, ctx.config(), id, { status: 'Done' });
}

const counted = (n, word) => `${n} ${word}${n === 1 ? '' : 's'}`;

// The family a delete takes, as the server counts it: the subtasks, the comments and the
// files (a comment's included) of the task and of its subtasks.
function familyOf(task) {
  const subtasks = Array.isArray(task.subtasks) ? task.subtasks : [];
  const files = (t) => (Number.isInteger(t.attachments_count) ? t.attachments_count : 0);
  return {
    subtasks: subtaskCount(task),
    comments: subtasks.reduce((sum, sub) => sum + commentCount(sub), commentCount(task)),
    files: subtasks.reduce((sum, sub) => sum + files(sub), files(task)),
  };
}

// TT-95: the open tasks that wait for it (the detail's `blocks`; a status that closes, as
// GET /api/statuses says, left out, read only when something is listed), as the dry run's
// second line: deleting it unblocks them. '' when none waits.
async function waitingLine(cfg, task) {
  const blocks = Array.isArray(task.blocks) ? task.blocks : [];
  if (blocks.length === 0) return '';
  const data = await request(cfg, 'GET', '/api/statuses');
  const statuses = data && Array.isArray(data.statuses) ? data.statuses : [];
  const closing = new Set(statuses.filter((s) => s.closes === true).map((s) => s.name));
  const names = blocks.filter((t) => !closing.has(t.status)).map((t) => `#${t.id} "${t.title}"`);
  if (names.length === 0) return '';
  if (names.length === 1) return `\n${names[0]} waits for it: deleting it unblocks it`;
  return `\n${names.slice(0, -1).join(', ')} and ${names[names.length - 1]} wait for it: deleting it unblocks them`;
}

function parseShown(raw) {
  const m = /^\s*(\d{1,9})\s*,\s*(\d{1,9})\s*,\s*(\d{1,9})\s*$/.exec(raw);
  if (!m) throw new UsageError(`--shown takes the dry run's three numbers S,C,F (subtasks, comments, files), e.g. --shown 1,3,1; got "${raw}"`);
  return { subtasks: Number(m[1]), comments: Number(m[2]), files: Number(m[3]) };
}

// Permanent, so an explicit --yes instead of a prompt: agents run this too.
// The task is read first: the dry run names what would go (TT-53: the facts and the
// line that deletes, no refusal to predict, TT-55), then what waits for it (`waitingLine`),
// and the DELETE sends those numbers
// (TT-86b): a family that changed in between is the server's 409 confirm_stale, exit 1
// with its message, nothing deleted. `--shown S,C,F` sends the dry run's numbers instead
// of this read's, so the confirmation holds across the two commands.
async function cmdDelete(ctx) {
  const id = parseId(ctx.args[0]);
  const shown = ctx.values.shown === undefined ? null : parseShown(ctx.values.shown);
  if (shown !== null && !ctx.values.yes) throw new UsageError('--shown goes with --yes: tasks delete ID --yes --shown S,C,F');
  const cfg = ctx.config();
  const path = `/api/tasks/${id}`;
  const task = expectObject(await request(cfg, 'GET', path), SHAPES.task, `GET ${path}`);
  const family = familyOf(task);
  if (!ctx.values.yes) {
    const { subtasks, comments, files } = family;
    const rest = `${counted(comments, 'comment')} and ${counted(files, 'file')}`;
    // a subtask has no subtasks to name
    const goes = isSubtask(task) ? rest : `${counted(subtasks, 'subtask')}, ${rest}`;
    throw new UsageError(
      `nothing deleted: #${id} "${task.title}", its ${goes} would be gone for good; ` +
        `to delete: tasks delete ${id} --yes --shown ${subtasks},${comments},${files}` +
        (await waitingLine(cfg, task)),
    );
  }
  const sent = shown ?? family;
  const query = new URLSearchParams({
    expected_subtasks: String(sent.subtasks),
    expected_comments: String(sent.comments),
    expected_files: String(sent.files),
  });
  await request(cfg, 'DELETE', path, { query, noContent: true });
  if (ctx.json) {
    return printJson({ id, deleted: true, subtasks_deleted: sent.subtasks, comments_deleted: sent.comments, files_deleted: sent.files });
  }
  const n = sent.subtasks;
  out(`deleted #${id}${n > 0 ? ` and its ${counted(n, 'subtask')}` : ''}`);
}

async function patchAndPrint(ctx, cfg, id, body) {
  const path = `/api/tasks/${id}`;
  const task = expectObject(await request(cfg, 'PATCH', path, { body }), SHAPES.task, `PATCH ${path}`);
  if (ctx.json) return printJson(task);
  out(`updated task #${task.id}\n${taskLink(cfg, task.id)}\n${formatTask(task)}`);
}

// The dashboard opens a task from its link: <url>/?task=<id>.
function taskLink(cfg, id) {
  return `${cfg.url}/?task=${id}`;
}

// TT-53: and a board from <url>/?board=<slug> (app/static/js/views.js, readPlace).
function boardLink(cfg, slug) {
  return `${cfg.url}/?board=${encodeURIComponent(slug)}`;
}

// TT-20a: `--file PATH` (repeatable) sends the comment with its files as multipart;
// TEXT is optional then (a comment of files alone). The files are checked first (exit
// 2, nothing sent), as `attach` checks them. TT-92: `--text-file PATH` gives TEXT.
async function cmdComment(ctx) {
  const id = parseId(ctx.args[0]);
  const text = readText(ctx.args[1], ctx.values['text-file'], 'TEXT', '--text-file');
  const paths = ctx.values.file ?? [];
  if (text === undefined && paths.length === 0) {
    throw new UsageError('comment needs TEXT, or --file PATH (or both): tasks comment ID "text" [--file PATH]; TEXT from a file: --text-file PATH');
  }
  if (ctx.values.big && paths.length === 0) throw new UsageError('--big goes with --file (a file over 5 MB)');
  const path = `/api/tasks/${id}/comments`;
  if (ctx.values['idempotency-key'] !== undefined) checkKey(ctx.values['idempotency-key']);
  let comment;
  if (paths.length > 0) {
    comment = await postCommentFiles(ctx, ctx.config(), id, text, paths);
  } else {
    const reply = await createOnce(ctx, ctx.config(), path, { body: text });
    comment = expectObject(reply, SHAPES.comment, `POST ${path}`);
  }
  const cfg = ctx.config();
  if (ctx.json) return printJson(comment);
  // TT-53: the task's link on line 2, as after add / update / done (kit round 1: the
  // agents composed it by hand)
  const taskId = comment.task_id ?? id;
  // TT-35: who its @username handles reached (the server parses the text)
  const named = mentionsText(comment);
  // TT-20a: the files it carries
  const files = filesText(comment.attachments);
  out(
    `added comment #${comment.id} to task #${taskId}\n${taskLink(cfg, taskId)}` +
      `${named ? `\nmentions: ${named}` : ''}${files ? `\nfiles: ${files}` : ''}`,
  );
}

export {
  boardLink,
  cmdAdd,
  cmdComment,
  cmdDelete,
  cmdDone,
  cmdUpdate,
  taskLink,
};
