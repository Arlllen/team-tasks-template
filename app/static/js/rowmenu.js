// The row's context menu (TT-34), pure: no DOM, no Vue, so
// tests/js/ergonomics.test.mjs imports this file directly. A right click on a
// table row, the `⋯` at the row's end, Shift+F10 / the Menu key on the
// focused row and the phone block's `⋯` open the same menu; this module says
// which items it has and where it stands.
import { isClosed } from './statuses.js';

export const DONE_STATUS = 'Done';
// Reopen puts the task back to work (the Done tab's status menu offers every
// status; the menu's one-click word takes the one that means "not finished").
export const REOPEN_STATUS = 'Working on it';

function isSubtask(task) {
  return task.parent_id !== null && task.parent_id !== undefined;
}

// Who may delete a task: anyone signed in, any task (TT-55, the owner
// 2026-09-24: the server's rule, docs/API.md; the protection is the
// confirmation dialog). The drawer's Delete link asks the same.
export function mayDelete(task, me) {
  return Boolean(me && task);
}

// The items, in order: Open, Comments (TT-69, UX round 3 F5: the comment bubble is
// out of the Tab order, so the keyboard reaches the comments here; the drawer opens
// at them with the focus in the box), Copy link, Create subtask (a top-level task
// that is not Done, on the Open tab only), Mark done / Reopen, Delete (for everyone
// signed in). TT-38b: "Done" there is any status that closes the task (Reopen still
// sets Working on it, Mark done still sets Done). `tab` is the view's tab ('open' | 'done'). A frame row of My tasks
// (TT-36: `context: true`, someone else's part of the plan) is read-only on the
// list: no Mark done / Reopen (its drawer still has every edit).
export function menuItems(task, { me = null, tab = 'open' } = {}) {
  const items = ['open', 'comments', 'copy'];
  const done = isClosed(task.status);
  if (tab === 'open' && !isSubtask(task) && !done) items.push('subtask');
  if (!task.context) items.push(done ? 'reopen' : 'done');
  if (mayDelete(task, me)) items.push('delete');
  return items;
}

// Where the menu stands (the popover rules of components.js `placePopover`,
// for a menu that opens at a point or under a control): `anchor` is a rect
// in window px ({ left, right, top, bottom }: a click's point has left = right,
// top = bottom), `size` the menu's { width, height }, `limits` the room it
// may use ({ left, right, top, bottom }: inside the window's gutters, left of
// an open drawer, under the top bar). It opens under the anchor, start-aligned
// (`align: 'end'`: its right edge on the anchor's right, the `⋯` button); it
// is pinned inside the limits on the left and right; it opens above the
// anchor when it would leave the bottom and there is room above, else it is
// pinned to the bottom. Returns { left, top, side } in window px.
export function placeMenu(anchor, size, limits, { align = 'start' } = {}) {
  let left = align === 'end' ? anchor.right - size.width : anchor.left;
  left = Math.max(limits.left, Math.min(left, limits.right - size.width));
  let top = anchor.bottom;
  let side = 'bottom';
  if (top + size.height > limits.bottom) {
    if (anchor.top - size.height >= limits.top) {
      top = anchor.top - size.height;
      side = 'top';
    } else {
      top = Math.max(limits.top, limits.bottom - size.height);
    }
  }
  return { left: Math.round(left), top: Math.round(top), side };
}

// An item's words: its dictionary entry, and for Comments the task's count in
// brackets when it has any ("Comments (3)"). `tr` is the page's translator.
export function itemLabel(item, task, tr) {
  const words = tr(`rowmenu.${item}`);
  const n = item === 'comments' && task ? Number(task.comments_count) || 0 : 0;
  return n > 0 ? `${words} (${n})` : words;
}

// The keys that open the menu on a focused row: Shift+F10 and the Menu key
// (`ContextMenu`), without Ctrl / Alt / Meta.
export function opensMenu(event) {
  if (event.ctrlKey || event.altKey || event.metaKey) return false;
  return event.key === 'ContextMenu' || (event.key === 'F10' && event.shiftKey);
}
