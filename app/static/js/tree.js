// Subtasks in the dashboard (TT-17), pure: no DOM, no Vue, so
// tests/js/tree.test.mjs imports this file directly. The server keeps
// subtasks one level deep (`parent_id`, docs/API.md, Subtasks) and lists a
// subtask right under its parent's place; this module turns such a flat list
// into the rows the table and the phone list draw: a parent, then, when it is
// expanded, its subtasks indented under it and an "Add subtask" row last; a
// subtask whose parent is not in the list is never lost (My tasks lists it
// flat with the parent's title after its own; a board lists it under a muted
// context row that names the parent). It also answers the order questions of
// TT-26 for two levels: which rows a move is judged against, and where a drop
// lands.

export function isSubtask(task) {
  return Boolean(task) && task.parent_id !== null && task.parent_id !== undefined;
}

// The key a row is known by in the DOM (`data-key`): a task row, the "Add
// subtask" row under a parent, the context row standing in for a parent
// that is not in the list.
export function rowKey(kind, id) {
  return `${kind}:${id}`;
}

// The filter with the family rule: every task must match on its own, and a
// parent also survives when one of its subtasks matches (it is then forced
// open so the match is on the screen). `matches(task)` is the plain filter;
// with no filter active every task passes and nothing is forced. `context`
// (TT-33, UX round 2 F5): the parents kept ONLY for a piece that matches,
// drawn muted (TT-36's context look) and never counted as a match.
export function filterFamilies(tasks, matches, { active = true } = {}) {
  if (!active) return { tasks: tasks.slice(), forced: new Set(), context: new Set() };
  const listed = new Set(tasks.map((task) => task.id));
  const hit = new Set(tasks.filter(matches).map((task) => task.id));
  const forced = new Set();
  for (const task of tasks) {
    if (isSubtask(task) && hit.has(task.id) && listed.has(task.parent_id)) forced.add(task.parent_id);
  }
  const context = new Set([...forced].filter((id) => !hit.has(id)));
  return { tasks: tasks.filter((task) => hit.has(task.id) || forced.has(task.id)), forced, context };
}

// The rows to draw, in order. Options:
//   nest      - false: every task is a flat row (My tasks: "no nesting"), a subtask with
//               `tail` (the parent's title after its own); true: a subtask sits under its parent
//   expanded  - (parent id) -> whether its subtasks are shown
//   addRows   - an "Add subtask" row closes every expanded parent's block (a board's Open tab)
//   adding    - (parent id) -> the row menu's Create subtask (TT-34): that parent's block is open
//               with its "Add subtask" row even before it has a piece
//   context   - (task id) -> the row is drawn muted: a parent kept only for a matching piece
//               (TT-33), a frame row of My tasks (TT-36: `context: true`, a parent or a piece
//               I am not on), at either depth
// A row: { key, kind: 'task' | 'add' | 'context', depth: 0 | 1, task?, id, parentId?, tail?,
//          hasKids?, kids?, done?, expanded?, last? (the last nested row of its block),
//          first? (the first nested row: it carries the block's id, `tt-kids-<parent>`),
//          controls? (an expanded parent whose block has a row: its toggle names that id) }.
export function buildRows(tasks, { nest = true, expanded = () => false, addRows = false, context = () => false, adding = () => false } = {}) {
  if (!nest) {
    return tasks.map((task) => ({ key: rowKey('t', task.id), kind: 'task', depth: 0, task, id: task.id, tail: isSubtask(task), context: Boolean(context(task.id)) }));
  }
  const listed = new Set(tasks.map((task) => task.id));
  const children = new Map(); // parent id -> its subtasks in the list, in order
  for (const task of tasks) {
    if (!isSubtask(task)) continue;
    if (!children.has(task.parent_id)) children.set(task.parent_id, []);
    children.get(task.parent_id).push(task);
  }
  const rows = [];
  const seenContext = new Set();
  // `named`: the block has a toggle above it, so its first row carries the block's id.
  const nested = (parentId, kids, withAdd, named = true) => {
    kids.forEach((kid, i) => {
      rows.push({ key: rowKey('t', kid.id), kind: 'task', depth: 1, task: kid, id: kid.id, parentId, first: named && i === 0, last: i === kids.length - 1 && !withAdd, context: Boolean(context(kid.id)) });
    });
    if (withAdd) rows.push({ key: rowKey('add', parentId), kind: 'add', depth: 1, id: parentId, parentId, first: named && kids.length === 0, last: true });
  };
  for (const task of tasks) {
    if (!isSubtask(task)) {
      const kids = children.get(task.id) || [];
      const hasKids = task.subtasks_total > 0 || kids.length > 0;
      const open = (hasKids && Boolean(expanded(task.id))) || (addRows && Boolean(adding(task.id)));
      rows.push({
        key: rowKey('t', task.id), kind: 'task', depth: 0, task, id: task.id,
        hasKids, kids: task.subtasks_total || kids.length, done: task.subtasks_done || 0, expanded: open,
        controls: open && (kids.length > 0 || addRows), context: Boolean(context(task.id)),
      });
      if (open) nested(task.id, kids, addRows);
      continue;
    }
    if (listed.has(task.parent_id)) continue; // drawn under its parent
    if (seenContext.has(task.parent_id)) continue; // drawn under the context row already
    seenContext.add(task.parent_id);
    const kids = children.get(task.parent_id);
    rows.push({ key: rowKey('c', task.parent_id), kind: 'context', depth: 0, id: task.parent_id, title: task.parent_title || '', kids: kids.length });
    nested(task.parent_id, kids, false, false);
  }
  return rows;
}

// TT-36: the frame rows of a My tasks list (`GET /api/tasks?mine=1`): a parent
// or a piece I am not on, there only to show the plan around my piece.
export function isFrame(task) {
  return Boolean(task && task.context);
}

// TT-36: my own rows of a list, the frame rows left out (review S3: what the
// context line's "N open across M boards" counts, views.js `personalCounts`).
export function ownRows(tasks) {
  return (tasks || []).filter((task) => !isFrame(task));
}

// TT-36: the parents that open by themselves on My tasks: those with a piece
// of mine in the list (the owner's rule: "a parent whose subtasks involve me
// is shown expanded"). A parent of mine whose pieces are all someone else's
// starts closed, as on a board.
export function parentsOfMine(tasks) {
  return new Set(tasks.filter((task) => isSubtask(task) && !isFrame(task)).map((task) => task.parent_id));
}

// The tasks on the screen, in row order (the flat list the rest of the app reads).
export function rowTasks(rows) {
  return rows.filter((row) => row.kind === 'task').map((row) => row.task);
}

// The ids a move of the task `id` is judged against (docs/API.md, Order: a
// level is one board's top-level tasks, or one parent's subtasks): the
// top-level rows for a top-level task, its siblings on the screen for a
// subtask. Empty when the task is not on the screen.
export function levelIds(rows, id) {
  const own = rows.find((row) => row.kind === 'task' && row.id === id);
  if (!own) return [];
  return rows
    .filter((row) => row.kind === 'task' && row.depth === own.depth && (own.depth === 0 || row.parentId === own.parentId))
    .map((row) => row.id);
}

function lastOfBlock(rows, parentId) {
  let last = null;
  for (const row of rows) if (row.depth === 1 && row.parentId === parentId) last = row;
  return last;
}

// Where a drop lands (TT-26 rules for two levels): the pointer is over the
// row `overKey`, in its upper (`before`) or lower half. A top-level task
// moves among top-level tasks: over a nested row it lands after that row's
// whole family, and a drop after an expanded parent also lands after its
// block. A subtask moves only among its siblings: over the parent's lower
// half it goes first, over the "Add subtask" row it goes last, anywhere
// else it cannot land. Returns { over, before, mark: { key, edge } } for
// order.js `dropAfter` (over / before) and the drop line (mark), or null.
export function dropTarget(rows, dragId, overKey, before) {
  const dragged = rows.find((row) => row.kind === 'task' && row.id === dragId);
  const overRow = rows.find((row) => row.key === overKey);
  if (!dragged || !overRow) return null;
  const mark = (row, edge) => ({ key: row.key, edge });
  if (dragged.depth === 0) {
    if (overRow.kind === 'context') return null;
    if (overRow.depth === 0) {
      if (before) return { over: overRow.id, before: true, mark: mark(overRow, 'before') };
      const tail = overRow.expanded ? lastOfBlock(rows, overRow.id) : null;
      return { over: overRow.id, before: false, mark: mark(tail || overRow, 'after') };
    }
    const parent = rows.find((row) => row.kind === 'task' && row.depth === 0 && row.id === overRow.parentId);
    if (!parent) return null; // a context block: nothing to land after
    return { over: parent.id, before: false, mark: mark(lastOfBlock(rows, parent.id) || parent, 'after') };
  }
  const siblings = rows.filter((row) => row.kind === 'task' && row.depth === 1 && row.parentId === dragged.parentId);
  if (overRow.kind === 'task' && overRow.depth === 1 && overRow.parentId === dragged.parentId) {
    return { over: overRow.id, before, mark: mark(overRow, before ? 'before' : 'after') };
  }
  if (overRow.kind === 'add' && overRow.parentId === dragged.parentId) {
    const last = siblings[siblings.length - 1];
    return { over: last.id, before: false, mark: mark(last, 'after') };
  }
  if (overRow.kind === 'task' && overRow.depth === 0 && overRow.id === dragged.parentId && !before) {
    const first = siblings[0];
    return { over: first.id, before: true, mark: mark(first, 'before') };
  }
  return null;
}

// The rows of `previous` that a fresh list no longer holds (`freshIds`), a
// family counted once. On a board (`nested`) a subtask leaves with its parent
// (a parent turned Done takes its Done subtasks along, a deleted one all of
// them), so a gone subtask whose parent is gone too is not a row of its own:
// `heads` are the rows to look up, `riders` maps a gone parent's id to the ids
// of the subtasks that went with it. Flat lists (My tasks) count every row.
export function goneFamilies(previous, freshIds, { nested = true } = {}) {
  const gone = previous.filter((task) => !freshIds.has(task.id));
  const riders = new Map();
  if (!nested) return { heads: gone, riders };
  const goneIds = new Set(gone.map((task) => task.id));
  const heads = [];
  for (const task of gone) {
    if (isSubtask(task) && goneIds.has(task.parent_id)) {
      if (!riders.has(task.parent_id)) riders.set(task.parent_id, []);
      riders.get(task.parent_id).push(task.id);
    } else {
      heads.push(task);
    }
  }
  return { heads, riders };
}

// The stored form of the expanded parents of a board ("12,15") and back.
export function expandedToText(ids) {
  return [...ids].filter((id) => Number.isInteger(id) && id > 0).join(',');
}

export function expandedFromText(text) {
  return new Set(
    String(text || '')
      .split(',')
      .map((part) => Number(part))
      .filter((id) => Number.isInteger(id) && id > 0),
  );
}
