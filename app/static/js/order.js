// The manual order and the header sort (TT-26 part B), pure: no DOM, no Vue,
// so tests/js/order.test.mjs imports this file directly. The server keeps the
// order as `position` per level and moves a task with `PATCH {after}`
// (docs/API.md, Order); this module turns rows and edges into that `after`.
// The sort rules are the CLI's (`tasks list --sort`): a task without the
// value (no deadline, nobody assigned, no label) goes LAST in both
// directions; ties keep the order the server listed.
import { isClosed, statusOrder } from './statuses.js';
import { isFrame, isSubtask } from './tree.js';

// `closed` (TT-28): the Done tab's date column shows the closing day, so its
// header sorts by `closed_at`; the Open tab's sorts by the deadline.
// `author` (TT-39): the requester's name (the Author column).
export const SORT_KEYS = ['title', 'status', 'assignees', 'author', 'deadline', 'label', 'board', 'closed'];
export const SORT_DIRS = ['asc', 'desc'];

// The value a task is sorted by under `key`, or null when it has none.
// `boardName` turns a slug into the name people read (My tasks sorts by it).
export function sortValue(task, key, boardName = (slug) => slug) {
  switch (key) {
    case 'title':
      return String(task.title || '');
    case 'status':
      // TT-38b: the list's order (Not Started / Working on it / Stuck / Done until an admin
      // moves one, the team's own after them); a status the list does not hold goes last.
      return statusOrder(task.status);
    case 'assignees': {
      const first = (task.assignees || [])[0];
      return first ? String(first.name || '') : null;
    }
    case 'author':
      return task.creator && task.creator.name ? String(task.creator.name) : null;
    case 'deadline':
      return task.deadline ? String(task.deadline) : null;
    case 'closed':
      return task.closed_at ? String(task.closed_at) : null;
    case 'label': {
      const label = String(task.label || '').trim();
      return label || null;
    }
    case 'board': {
      const name = String(boardName(task.board) || '').trim();
      return name || null;
    }
    default:
      return null;
  }
}

function compareValues(a, b, collator) {
  if (typeof a === 'number' && typeof b === 'number') return a - b;
  if (typeof a === 'string' && typeof b === 'string') return collator.compare(a, b);
  return a < b ? -1 : a > b ? 1 : 0;
}

// The tie-break inside a status group (TT-33, UX round 2 F10: "inside a
// status group the order is not by deadline"): the deadline ascending in
// both directions, no date last; then the manual order.
function byDeadline(a, b) {
  const x = a.deadline ? String(a.deadline) : null;
  const y = b.deadline ? String(b.deadline) : null;
  if (x === y) return 0;
  if (x === null) return 1;
  if (y === null) return -1;
  return x < y ? -1 : 1;
}

// A stable sort of `tasks` by `sort` ({ key, dir }); `null` gives a copy in
// the given order. Text compares with the UI's locale (uk / ru / en aware).
export function sortTasks(tasks, sort, { locale = 'en', boardName } = {}) {
  if (!sort || !SORT_KEYS.includes(sort.key)) return tasks.slice();
  const collator = new Intl.Collator(locale);
  const sign = sort.dir === 'desc' ? -1 : 1;
  const tie = sort.key === 'status' ? byDeadline : () => 0;
  return tasks
    .map((task, index) => ({ task, index, value: sortValue(task, sort.key, boardName) }))
    .sort((x, y) => {
      if (x.value === null || y.value === null) {
        if (x.value === y.value) return x.index - y.index;
        return x.value === null ? 1 : -1; // an empty value last, whatever the direction
      }
      return sign * compareValues(x.value, y.value, collator) || tie(x.task, y.task) || x.index - y.index;
    })
    .map((entry) => entry.task);
}

// ---------------------------------------------------------------- My tasks by urgency (TT-36)

// My tasks' own order (owner, 2026-09-24 ~17:20: a teammate missed the landing
// tasks that sat far down her list): what its Open tab shows while no header
// sort is on, and what the third header click returns to. The view's name for
// it (the context line's "Sorted: urgency").
export const URGENCY = 'urgency';

// A date or null, the earliest first and null last.
function byDate(x, y) {
  if (x === y) return 0;
  if (x === null) return 1;
  if (y === null) return -1;
  return x < y ? -1 : 1;
}

function earliest(dates) {
  return dates.reduce((best, date) => (date !== null && (best === null || date < best) ? date : best), null);
}

// The My tasks list (`GET /api/tasks?mine=1&include_subtasks=1`, in the board
// order: a family takes its parent's place) in the order of urgency: overdue
// first, the most overdue at the top, then by deadline, then the undated in
// the board order. That is the deadline ascending, since every overdue date
// is before every other one. A family moves as one: a parent I am not on (a
// frame row, `context: true`) is placed by the earliest deadline among MY open
// subtasks under it, its own deadline aside; a parent of mine by the earliest
// of its own deadline and my subtasks'; a subtask whose parent is not in the
// list (a Done parent) by its own. Inside a family: the parent, my subtasks
// by their deadlines, then the others' in the board order. Ties, and the
// families with no date at all, keep the board order.
export function urgencyOrder(tasks) {
  const families = new Map(); // family id -> { index, head, kids: [{ task, index }] }
  tasks.forEach((task, index) => {
    const id = isSubtask(task) ? task.parent_id : task.id;
    if (!families.has(id)) families.set(id, { index, head: null, kids: [] });
    const family = families.get(id);
    if (isSubtask(task)) family.kids.push({ task, index });
    else family.head = task;
  });
  const mine = (task) => !isFrame(task);
  const date = (task) => (task.deadline ? String(task.deadline) : null);
  const placed = [...families.values()].map((family) => {
    const own = family.kids.filter((kid) => mine(kid.task) && !isClosed(kid.task.status)).map((kid) => date(kid.task));
    const head = family.head && mine(family.head) ? [date(family.head)] : [];
    return { ...family, key: earliest([...head, ...own]) };
  });
  placed.sort((a, b) => byDate(a.key, b.key) || a.index - b.index);
  const out = [];
  for (const family of placed) {
    if (family.head) out.push(family.head);
    const kids = family.kids.filter((kid) => mine(kid.task));
    kids.sort((a, b) => byDate(date(a.task), date(b.task)) || a.index - b.index);
    out.push(...kids.map((kid) => kid.task), ...family.kids.filter((kid) => !mine(kid.task)).map((kid) => kid.task));
  }
  return out;
}

// The hint under a sorted table (TT-33, F10): the column, then an arrow (up
// for ascending, down for descending), then the link back to the board order.
export function sortArrow(sort) {
  if (!sort) return '';
  return sort.dir === 'desc' ? '↓' : '↑';
}

// What a click on the header of `key` does to the current sort: none ->
// ascending -> descending -> none; a click on another column starts it ascending.
export function nextSort(current, key) {
  if (!current || current.key !== key) return { key, dir: 'asc' };
  if (current.dir === 'asc') return { key, dir: 'desc' };
  return null;
}

// The stored form of a sort choice ("deadline:asc") and back; anything else is null.
export function sortToText(sort) {
  return sort ? `${sort.key}:${sort.dir}` : '';
}

export function sortFromText(text) {
  const parts = String(text || '').split(':');
  if (parts.length !== 2) return null;
  const [key, dir] = parts;
  return SORT_KEYS.includes(key) && SORT_DIRS.includes(dir) ? { key, dir } : null;
}

// ---------------------------------------------------------------- the manual order

// `list` with the task `id` moved right after the task `after` (null = to the
// top); the same list when either is missing.
export function moveAfter(list, id, after) {
  const moving = list.find((task) => task.id === id);
  if (!moving) return list.slice();
  const rest = list.filter((task) => task.id !== id);
  if (after === null) return [moving, ...rest];
  const at = rest.findIndex((task) => task.id === after);
  if (at === -1) return list.slice();
  return [...rest.slice(0, at + 1), moving, ...rest.slice(at + 1)];
}

// The `after` of a keyboard move (Alt+ArrowUp: -1, Alt+ArrowDown: +1) of the
// row `id` inside the rows `ids`: the row two above (null at the top) or the
// row below; undefined when it cannot move (first row up, last row down).
export function stepAfter(ids, id, direction) {
  const at = ids.indexOf(id);
  if (at === -1) return undefined;
  if (direction < 0) {
    if (at === 0) return undefined;
    return at >= 2 ? ids[at - 2] : null;
  }
  if (at >= ids.length - 1) return undefined;
  return ids[at + 1];
}

// The `after` of a drop of the row `id` on the row `over`: on its upper half
// (`before`) the dragged row lands above it, else below it. Undefined when the
// drop would leave the row where it is (its own edges, the edge it already
// touches), so no PATCH goes out for a drag that changed nothing.
export function dropAfter(ids, id, over, before) {
  const at = ids.indexOf(id);
  const target = ids.indexOf(over);
  if (at === -1 || target === -1) return undefined;
  const after = before ? (target === 0 ? null : ids[target - 1]) : over;
  const current = at === 0 ? null : ids[at - 1];
  if (after === id || after === current) return undefined;
  return after;
}
