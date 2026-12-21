// tasks CLI: the output: printing, tables, people, a task's fields.

import { nonEmpty } from './config.mjs';
import { deadlineText } from './dates.mjs';

// `list` names this many assignees per task, then "+N" for the rest.
const LIST_ASSIGNEES = 3;

// ------------------------------------------------------------------- output

// Whether the command printed its result already (`config` prints, then exits 2
// when a value is missing): the JSON error is then left out.
let printed = false;

function out(text) {
  printed = true;
  process.stdout.write(`${text}\n`);
}

function printJson(data) {
  out(JSON.stringify(data, null, 2));
}

// A cell left empty on purpose (no '-'): the COMMENTS column of a task with none.
const BLANK = Symbol('blank');

function cell(value) {
  if (value === BLANK) return '';
  if (value === null || value === undefined || value === '') return '-';
  return String(value).replace(/[\r\n\t]+/g, ' ');
}

function textWidth(text) {
  return [...text].length;
}

// `headers` null: aligned rows without a header line (rows must not be empty).
function table(headers, rows, indent = '') {
  const all = [...(headers ? [headers] : []), ...rows].map((row) => row.map(cell));
  const widths = all[0].map((_, i) => Math.max(...all.map((row) => textWidth(row[i]))));
  return all
    .map((row) => indent + row.map((c, i) => (i === row.length - 1 ? c : c + ' '.repeat(widths[i] - textWidth(c)))).join('  '))
    .join('\n');
}

function fieldBlock(pairs) {
  const width = Math.max(...pairs.map(([key]) => key.length)) + 1;
  return pairs.map(([key, value]) => `${`${key}:`.padEnd(width)}  ${cell(value)}`).join('\n');
}

function indentText(text, spaces) {
  const pad = ' '.repeat(spaces);
  return String(text)
    .split(/\r?\n/)
    .map((line) => pad + line)
    .join('\n');
}

function personLong(person) {
  if (!person) return null;
  const name = person.name ?? `#${person.id}`;
  return person.username ? `${name} (@${person.username})` : name;
}

function personShort(person) {
  if (!person) return null;
  return person.username ? `@${person.username}` : person.name ?? `#${person.id}`;
}

// The ASSIGNEES cell of `list`: the first LIST_ASSIGNEES people, then "+N".
function assigneesShort(people) {
  const shown = people.slice(0, LIST_ASSIGNEES).map(personShort).join(', ');
  const rest = people.length - LIST_ASSIGNEES;
  return rest > 0 ? `${shown} +${rest}` : shown;
}

// A previous description (TT-42) is up to 20 KB: one line of the table names its
// length; --json has the text.
const PREVIOUS_SHOWN = 60;

function formatPayload(payload) {
  if (payload === null || payload === undefined) return null;
  if (typeof payload === 'string') return payload;
  if (typeof payload === 'object' && Object.keys(payload).length === 0) return null;
  return JSON.stringify(payload, (key, value) =>
    key === 'previous_description' && typeof value === 'string' && value.length > PREVIOUS_SHOWN
      ? `${value.slice(0, PREVIOUS_SHOWN).replace(/\s+/g, ' ')}... (${value.length} characters; --json has it all)`
      : value,
  );
}

// Subtasks (TT-15 on the server): a task with `parent_id` is a subtask, one
// level deep, on its parent's board. Every subtask object carries
// `parent_title`; a server older than subtasks sends neither key.
function isSubtask(task) {
  return task.parent_id !== null && task.parent_id !== undefined;
}

// "#12 Landing", or "#12" when the server sent no parent_title.
function parentRef(task) {
  return nonEmpty(task.parent_title) ? `#${task.parent_id} ${task.parent_title}` : `#${task.parent_id}`;
}

// The direct subtasks of a task, Done ones included: `subtasks_total`, or the
// `subtasks` list of a detail reply; 0 from a server older than subtasks.
function subtaskCount(task) {
  if (Number.isInteger(task.subtasks_total)) return task.subtasks_total;
  return Array.isArray(task.subtasks) ? task.subtasks.length : 0;
}

// A task's comments (TT-34): `comments_count`, 0 from a server without it.
function commentCount(task) {
  return Number.isInteger(task.comments_count) ? task.comments_count : 0;
}

// TT-20a: a file's size, "900 B", "412 KB", "1.2 MB".
function formatSize(bytes) {
  if (!Number.isFinite(bytes)) return '?';
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${Math.round(bytes / 1024)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

// TT-20a: files as `show` prints them, "#31 shot.png (1.2 MB), #32 brief.pdf (1.1 MB)";
// null when there are none (or the server predates files).
function filesText(files) {
  if (!Array.isArray(files) || files.length === 0) return null;
  return files.map((f) => `#${f.id} ${f.filename} (${formatSize(f.size)})`).join(', ');
}

// TT-35: who a text's @username handles name (`mentions` on a task or a comment), as
// "@a, @b"; null when there are none or the server predates mentions.
function mentionsText(item) {
  const people = Array.isArray(item.mentions) ? item.mentions : [];
  return people.length ? people.map(personShort).join(', ') : null;
}

// TT-77: what a task waits for, "#961 Texts (Done), #962 Landing (Stuck)": each id of
// `blocked_by` with its title and status when `blockers` (show's batch read) has it, else
// the id alone; null when it waits for nothing.
function blockedByText(task, blockers) {
  const ids = Array.isArray(task.blocked_by) ? task.blocked_by : [];
  if (ids.length === 0) return null;
  const known = new Map((blockers ?? []).map((t) => [t.id, t]));
  return ids.map((id) => (known.has(id) ? `#${id} ${known.get(id).title} (${known.get(id).status})` : `#${id}`)).join(', ');
}

// TT-77: what waits for a task (a detail reply's `blocks`), "#963 Launch, #964 Report".
function blocksText(task) {
  const tasks = Array.isArray(task.blocks) ? task.blocks : [];
  return tasks.length ? tasks.map((t) => `#${t.id} ${t.title}`).join(', ') : null;
}

function formatTask(task, { blockers } = {}) {
  const pairs = [
    ['id', task.id],
    ['title', task.title],
    ...(isSubtask(task) ? [['parent', parentRef(task)]] : []),
    ['status', task.status],
    // TT-75: a Repeating chain (a detail reply); each line only while that task exists.
    ...(Number.isInteger(task.repeated_from) ? [['repeat of', `#${task.repeated_from}`]] : []),
    ...(Number.isInteger(task.repeated_as) ? [['next repeat', `#${task.repeated_as}`]] : []),
    // TT-77: its dependencies, each line only when there is one
    ...(blockedByText(task, blockers) ? [['blocked by', blockedByText(task, blockers)]] : []),
    ...(blocksText(task) ? [['blocks', blocksText(task)]] : []),
    ['assignees', task.assignees.map(personLong).join(', ')],
    ['created by', personLong(task.creator)],
    ['deadline', deadlineText(task.deadline)],
    ['label', task.label],
    ['board', task.board],
    ['created_at', task.created_at],
    ['updated_at', task.updated_at],
    ['closed_at', task.closed_at],
    // TT-42: what `update --revision N` names; a server older than it sends none.
    ...(Number.isInteger(task.revision) ? [['revision', task.revision]] : []),
    // TT-35: the people the description names; the line only when there are some.
    ...(mentionsText(task) ? [['mentions', mentionsText(task)]] : []),
  ];
  if (!Array.isArray(task.comments)) pairs.push(['comments', task.comments_count]);
  const parts = [fieldBlock(pairs)];
  if (task.description) parts.push('', 'description:', indentText(task.description, 2));
  // TT-20a: the task's own files (a detail reply), then each comment's under its body;
  // "tasks download ID" saves one.
  if (Array.isArray(task.attachments) && task.attachments.length > 0) {
    parts.push('', `files (${task.attachments.length}): ${filesText(task.attachments)}`);
  }
  // Only a detail reply (show) has the list; a task without subtasks prints none.
  if (Array.isArray(task.subtasks) && task.subtasks.length > 0) {
    // TT-38a: the server's count of the closed pieces (Done and every closing status)
    const done = Number.isInteger(task.subtasks_done) ? task.subtasks_done : task.subtasks.filter((s) => s.status === 'Done').length;
    const rows = task.subtasks.map((s) => [`#${s.id}`, s.status, assigneesShort(s.assignees), s.title]);
    parts.push('', `subtasks (${done}/${task.subtasks.length} done):`, table(null, rows, '  '));
  }
  if (Array.isArray(task.comments)) {
    parts.push('', `comments (${task.comments.length}):`);
    for (const c of task.comments) {
      const named = mentionsText(c);
      const files = filesText(c.attachments);
      parts.push(`  #${c.id}  ${cell(c.created_at)}  ${cell(personLong(c.author))}${named ? `  mentions: ${named}` : ''}`);
      // TT-20a: a comment of files alone has no text line, only its files
      if (c.body || !files) parts.push(indentText(c.body ?? '', 4));
      if (files) parts.push(`    files: ${files}`);
    }
  }
  if (Array.isArray(task.events)) {
    parts.push('', `events (${task.events.length}):`);
    if (task.events.length > 0) {
      const rows = task.events.map((e) => [e.created_at, e.type, e.actor ? e.actor.name : null, formatPayload(e.payload)]);
      parts.push(table(['WHEN', 'TYPE', 'ACTOR', 'PAYLOAD'], rows, '  '));
    }
  }
  return parts.join('\n');
}

export {
  assigneesShort,
  BLANK,
  commentCount,
  fieldBlock,
  filesText,
  formatSize,
  formatTask,
  isSubtask,
  LIST_ASSIGNEES,
  mentionsText,
  out,
  parentRef,
  personLong,
  personShort,
  printed,
  printJson,
  subtaskCount,
  table,
};
