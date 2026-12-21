// The statuses on the page (TT-38b), pure: no DOM, no Vue, so tests/js/statuses.test.mjs
// imports this file directly. The list is the server's (`GET /api/statuses`, docs/API.md
// Statuses): the five built-ins and up to 8 of the team's own, in position order, each
// `{ id, name, color, closes, builtin, position, tasks }`. A task stores its status by
// NAME, so every question here is asked by the name.
//
// Where the list comes from: the store reads it at sign-in and in every refresh
// (store/poll.js `loadStatuses`) and hands this module a getter (`useStatusList`), so a
// Vue computed that asks `isClosed` reads `store.statuses` and follows it. Until the list
// has come (and in a Node test that sets none) the five built-ins stand in: `Done` alone
// closes, the order is the workflow order. Every function also takes the list as its
// last argument, which the tests use.
//
// "Closed" = the status closes the task (`Done`, and a status of the team's own made to
// close by an agent: the site offers no such switch, the owner's answer of 2026-09-26).
// Everything that hides, counts or lists "Done" asks `isClosed`; only the built-in Done
// celebrates, is "Mark done" and "done N days late".

export const DONE = 'Done';
// A new task starts here whatever the order (the server's rule): never "the first of the list".
export const DEFAULT_STATUS = 'Not Started';
// A weekly chore's status, a top-level task's only (TT-86d: StatusMenu's `piece`).
export const REPEATING = 'Repeating';
// TT-75: Repeating, the fifth, right after Not Started (the server's position 15).
export const BUILTINS = ['Not Started', 'Repeating', 'Working on it', 'Stuck', 'Done'];
// The `data-status` a built-in's cell and block key on (tokens.css `--status-<key>-*`);
// every other name is `custom`, painted by its colour (`data-color`).
const BUILTIN_KEYS = {
  'Not Started': 'not-started',
  Repeating: 'repeating',
  'Working on it': 'working',
  Stuck: 'stuck',
  Done: 'done',
};
const BUILTIN_COLORS = { 'Not Started': 'dark', Repeating: 'indigo', 'Working on it': 'orange', Stuck: 'red', Done: 'green' };
const BUILTIN_POSITIONS = { 'Not Started': 10, Repeating: 15, 'Working on it': 20, Stuck: 30, Done: 40 };
// Asana's 16 hues (TT-37, _work/design/reference/asana-ui.md), in its picker's order: the
// colours a status of the team's own may take (app/statuses.py PALETTE).
export const PALETTE = ['none', 'red', 'orange', 'yellow-orange', 'yellow', 'yellow-green', 'green', 'blue-green', 'aqua', 'blue', 'indigo', 'purple', 'magenta', 'hot-pink', 'pink', 'cool-gray'];
// The add row's first colour: the first of these no status wears yet, the hues farthest
// from the built-ins' orange, red and green first (a second status added in a row gets
// another colour without a click).
const SUGGESTED = ['blue', 'purple', 'aqua', 'yellow', 'indigo', 'pink', 'blue-green', 'magenta', 'yellow-green', 'hot-pink', 'yellow-orange', 'cool-gray', 'none', 'red', 'orange', 'green'];

let source = () => null;

// The store's getter of the list (store/state.js): read on every call, so a computed follows it.
export function useStatusList(read) {
  source = typeof read === 'function' ? read : () => null;
}

function given(list) {
  const found = list === undefined ? source() : list;
  return Array.isArray(found) && found.length ? found : null;
}

const FALLBACK = BUILTINS.map((name) => ({ id: null, name, color: BUILTIN_COLORS[name], closes: name === DONE, builtin: true, position: BUILTIN_POSITIONS[name], tasks: null }));

// The list in position order (ties by id), or the five until it comes.
export function statusList(list) {
  const known = given(list);
  if (!known) return FALLBACK;
  return known
    .map((status, index) => ({ status, index }))
    .sort((a, b) => (Number(a.status.position) || 0) - (Number(b.status.position) || 0) || a.index - b.index)
    .map((item) => item.status);
}

export function findStatus(name, list) {
  return statusList(list).find((status) => status.name === name) || null;
}

export function isBuiltin(name) {
  return Object.prototype.hasOwnProperty.call(BUILTIN_KEYS, name);
}

// Whether a task in this status is finished business (hidden from Open, listed on Done).
// A name the list does not hold (yet) closes only when it is Done.
export function isClosed(status, list) {
  const found = findStatus(status, list);
  return found ? Boolean(found.closes) : status === DONE;
}

// The Open tab's status filter: the statuses that keep a task open, in order.
export function openStatuses(list) {
  return statusList(list)
    .filter((status) => !status.closes)
    .map((status) => status.name);
}

// The header sort by status (TT-26): the list's order; a name it does not hold goes last.
export function statusOrder(name, list) {
  const index = statusList(list).findIndex((status) => status.name === name);
  return index === -1 ? statusList(list).length : index;
}

// The cell's and the block's `data-status`: a built-in's own key, else `custom`.
export function statusKind(name) {
  return BUILTIN_KEYS[name] || 'custom';
}

// A custom status's hue (`data-color`), or null: a built-in keeps its own tokens, and a
// name the list does not hold (or a colour outside the palette) wears the custom rule's
// default, cool grey.
export function statusColor(name, list) {
  if (isBuiltin(name)) return null;
  const found = findStatus(name, list);
  return found && PALETTE.includes(found.color) ? found.color : null;
}

// The whole name as a tooltip where a block may cut it (a status of the team's own, up to
// 24 characters in a 120 px block), null for a built-in (its word fits, no tooltip).
export function statusTitle(name) {
  return isBuiltin(name) ? null : name;
}

// The team's own statuses in the list.
export function customCount(list) {
  return statusList(list).filter((status) => !status.builtin).length;
}

export function suggestColor(list) {
  const used = new Set(statusList(list).map((status) => status.color));
  return SUGGESTED.find((hue) => !used.has(hue)) || SUGGESTED[0];
}

// ---------------------------------------------------------------- the Statuses window

// Who renames and deletes: an admin (the server's `AdminUser`; `GET /api/me` carries the role).
export function isAdmin(me) {
  return Boolean(me && me.role === 'admin');
}

// What a row of the window offers: Rename and Delete on the team's own statuses, to an
// admin; nothing on a built-in, nothing to a member (they add, and that is all).
export function rowActions(status, me) {
  if (!status || status.builtin || !isAdmin(me)) return [];
  return ['rename', 'delete'];
}

// Whether a row of the window says "closes the task": on a status of the team's own that
// closes it, never on the built-in Done. The site cannot make a closing status, so in the
// usual list the words would stand on Done alone, where they explain nothing (the review of
// TT-38b, S1, as the orchestrator leaned).
export function showsClosing(status) {
  return Boolean(status && status.closes && !status.builtin);
}

// Whether a row of the window is the one being renamed, or the one Delete asks about: by a
// set id alone. The five that stand in before the list comes carry no id (null) and "none
// chosen" is null too, so comparing the ids alone put every row in both states at once (four
// empty rename fields, four delete questions: the review of TT-38b).
export function isChosenRow(chosen, status) {
  return chosen !== null && chosen !== undefined && Boolean(status) && status.id === chosen;
}

// What Delete asks: with tasks in the status, where they go (every other status, in
// order, the first one chosen); with none, only whether.
export function deleteAsk(status, list) {
  const tasks = Number(status && status.tasks) || 0;
  if (!tasks) return { move: false, tasks: 0, targets: [] };
  const targets = statusList(list).filter((other) => other.name !== status.name);
  return { move: true, tasks, targets };
}

// The dictionary key of the words a refusal of the server shows under the field (the
// page does not check the rule itself: one rule, the server's), or null for an error
// with no words of its own (the generic "could not save").
export function refusalKey(code) {
  return (
    {
      bad_status_name: 'statuses.rule',
      status_exists: 'statuses.exists',
      too_many_statuses: 'statuses.tooMany',
      bad_color: 'statuses.badColor',
      status_protected: 'statuses.protected',
      status_in_use: 'statuses.inUse',
      forbidden: 'statuses.forbidden',
      not_found: 'statuses.gone',
    }[code] || null
  );
}
