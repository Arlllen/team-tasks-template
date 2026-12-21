// tasks CLI: the order commands: reorder (beautify) and move.

import { expectObject, listFrom, request, SHAPES, snippet } from './api.mjs';
import { parseId } from './args.mjs';
import { boardLink, taskLink } from './commands_write.mjs';
import { ApiError, UsageError } from './errors.mjs';
import { out, printJson } from './format.mjs';

// reorder / beautify: PUT the order of a board's top-level tasks, or of the
// subtasks of --parent. The ids named go first; the server keeps the rest in
// their relative order below them.
async function cmdReorder(ctx) {
  const v = ctx.values;
  if (v.board !== undefined && v.parent !== undefined) {
    throw new UsageError('use either --board SLUG (a board\'s tasks) or --parent ID (the subtasks of a task), not both');
  }
  if (v.board === undefined && v.parent === undefined) {
    throw new UsageError(`${ctx.name} needs --board SLUG (the board's tasks, slugs: tasks boards) or --parent ID (the subtasks of that task)`);
  }
  if (v.board !== undefined && v.board.trim() === '') throw new UsageError('--board needs a board slug - run "tasks boards"');
  const ids = ctx.args.map(parseId);
  const twice = ids.find((id, i) => ids.indexOf(id) !== i);
  if (twice !== undefined) throw new UsageError(`task #${twice} is listed twice`);
  const parent = v.parent === undefined ? null : parseId(v.parent);
  const path = parent === null ? `/api/boards/${encodeURIComponent(v.board)}/order` : `/api/tasks/${parent}/order`;
  const cfg = ctx.config();
  const data = await request(cfg, 'PUT', path, { body: { ids } });
  if (!data || typeof data !== 'object' || !Array.isArray(data.ids) || !data.ids.every(Number.isInteger)) {
    throw new ApiError('bad_response', `expected {"ids": [...]} from PUT ${path}, got: ${snippet(JSON.stringify(data))}`);
  }
  if (ctx.json) return printJson(data);
  const where = parent === null ? `board ${v.board}` : `the subtasks of #${parent}`;
  const rest = data.ids.length - ids.length;
  const others = rest > 0 ? `, then the other ${rest} in their order` : '';
  // TT-53: the link on line 2: the board's (kit round 1: an agent had none to give), or
  // with --parent the parent's task, where its subtasks show in the new order
  const link = parent === null ? boardLink(cfg, v.board) : taskLink(cfg, parent);
  out(`reordered ${where}: ${ids.map((id) => `#${id}`).join(', ')} first${others}\n${link}`);
}

// move: one PATCH {after}. --bottom needs the task's level first: the board's
// top-level tasks (Done included) or the parent's subtasks, both in order.
async function cmdMove(ctx) {
  const v = ctx.values;
  const id = parseId(ctx.args[0]);
  const picked = [v.after !== undefined, v.top === true, v.bottom === true].filter(Boolean).length;
  if (picked !== 1) throw new UsageError('move needs exactly one of --after ID, --top, --bottom');
  const after = v.after === undefined ? undefined : parseId(v.after);
  if (after === id) throw new UsageError(`task #${id} cannot move after itself`);
  const cfg = ctx.config();
  const path = `/api/tasks/${id}`;
  let target = after ?? null;
  let where = after === undefined ? 'to the top' : `after #${after}`;
  if (v.bottom) {
    where = 'to the bottom';
    const task = expectObject(await request(cfg, 'GET', path), SHAPES.task, `GET ${path}`);
    let level;
    if (task.parent_id === null || task.parent_id === undefined) {
      const query = new URLSearchParams({ board: String(task.board), include_done: '1' });
      level = listFrom(await request(cfg, 'GET', '/api/tasks', { query }), 'tasks', SHAPES.task);
    } else {
      const parentPath = `/api/tasks/${task.parent_id}`;
      const parent = await request(cfg, 'GET', parentPath);
      level = listFrom(parent, 'subtasks', SHAPES.task);
    }
    const last = level.at(-1);
    if (!last || last.id === id) {
      if (ctx.json) return printJson(task);
      return out(`task #${id} is already at the bottom\n${taskLink(cfg, id)}`);
    }
    target = last.id;
  }
  const task = expectObject(await request(cfg, 'PATCH', path, { body: { after: target } }), SHAPES.task, `PATCH ${path}`);
  if (ctx.json) return printJson(task);
  out(`moved task #${task.id} ${where}\n${taskLink(cfg, task.id)}`);
}

export {
  cmdMove,
  cmdReorder,
};
