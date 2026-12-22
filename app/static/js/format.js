// Pure formatting helpers: statuses, European dates, people, initials, discs.
// No DOM, no Vue: tests/js/dashboard.test.mjs imports this file directly.
// TT-38b: the statuses themselves (the list, closed, the order, the colours) live in
// statuses.js; Done is re-exported here for the old imports.
import { DONE, isClosed } from './statuses.js';

export { DONE };

const STATUS_KEYS = {
  'Not Started': 'not-started',
  'Working on it': 'working',
  Stuck: 'stuck',
  Done: 'done',
  Repeating: 'repeating', // TT-75: the fifth built-in, its own tokens like the four
};

// The data-status value the kit's status rules key on.
export function statusKey(status) {
  return STATUS_KEYS[status] || 'not-started';
}

export function pad(n) {
  return String(n).padStart(2, '0');
}

// Local calendar date as YYYY-MM-DD.
export function todayIso(now = new Date()) {
  return `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}`;
}

// "24.09.2026": a date always carries its year (the team, 2026-12-22: a list read or
// exported later must say which year a task was due); "" for no date.
export function formatDate(iso) {
  if (!iso || typeof iso !== 'string') return '';
  const [y, m, d] = iso.split('-');
  if (!y || !m || !d) return iso;
  return `${d}.${m}.${y}`;
}

// "24.09.2026" always (the new-task row, where the year matters before saving).
export function formatDateFull(iso) {
  if (!iso || typeof iso !== 'string') return '';
  const [y, m, d] = iso.split('-');
  return y && m && d ? `${d}.${m}.${y}` : iso;
}

// A past deadline on a task that is still open. A finished task (Done, or any status that
// closes it, TT-38b) is never overdue.
export function isOverdue(task, now = new Date()) {
  return Boolean(task && task.deadline) && !isClosed(task.status) && task.deadline < todayIso(now);
}

// "09.09 13:37" (local time), with the year when it is not this year.
export function formatStamp(timestamp, now = new Date()) {
  const when = new Date(timestamp);
  if (Number.isNaN(when.getTime())) return '';
  const day = `${pad(when.getDate())}.${pad(when.getMonth() + 1)}`;
  const date = when.getFullYear() === now.getFullYear() ? day : `${day}.${when.getFullYear()}`;
  return `${date} ${pad(when.getHours())}:${pad(when.getMinutes())}`;
}

function words(name) {
  return String(name || '').trim().split(/\s+/).filter(Boolean);
}

// "Anna Kovalenko" -> "AK"; a single word -> its first two letters.
export function initials(name) {
  const parts = words(name);
  if (!parts.length) return '?';
  if (parts.length === 1) return Array.from(parts[0]).slice(0, 2).join('').toUpperCase();
  const first = Array.from(parts[0])[0];
  const last = Array.from(parts[parts.length - 1])[0];
  return `${first}${last}`.toUpperCase();
}

// The first word of a name: the collapsed people cells show first names.
export function shortName(name) {
  return words(name)[0] || String(name || '');
}

// One of the six disc colours, deterministic per user id (the kit's mapping).
export function discOf(id) {
  const n = Number(id);
  return Number.isFinite(n) && n > 0 ? ((Math.floor(n) - 1) % 6) + 1 : 1;
}

// The photo in a person's disc (TT-14), or null for the initials. Only a person
// the server says has one is ever requested: `has_avatar` on the person (a
// task's assignees and creator, a User) or `known`, what /api/users said about
// that id (comment authors carry no flag). `known === 'broken'`: the photo
// failed to load, so the initials stay until the page reloads.
export function avatarSrc(person, known) {
  if (!person || person.id == null || known === 'broken') return null;
  return person.has_avatar === true || known === true ? `/avatars/${person.id}` : null;
}

// Zero, one, two, or two + "+N" (comprehension section 3, "Faces").
// `label` turns a person into the name shown (default: the first name).
export function peopleSummary(people, label = (person) => shortName(person.name)) {
  const list = Array.isArray(people) ? people : [];
  const shown = list.slice(0, 2);
  return {
    discs: shown,
    names: shown.map(label).join(', '),
    more: Math.max(0, list.length - 2),
  };
}

// "A", "A and B", "A, B and C".
export function joinNames(names, andWord) {
  if (names.length <= 1) return names.join('');
  return `${names.slice(0, -1).join(', ')} ${andWord} ${names[names.length - 1]}`;
}

export function interpolate(text, vars) {
  if (!vars) return text;
  return text.replace(/\{(\w+)\}/g, (match, key) => (key in vars ? String(vars[key]) : match));
}

// The browser tab's title (TT-25, owner): where you are, then the app, the
// middle dot between. A task's title is cut at about 60 characters. Pure:
// the caller passes the translated words and the task's board name.
export const TITLE_CUT = 60;

export function cutTitle(text, max = TITLE_CUT) {
  const whole = String(text || '').trim();
  return whole.length <= max ? whole : `${whole.slice(0, max).trimEnd()}…`;
}

export function pageTitle({ app, view = '', done = '', task = null, signIn = '' }) {
  if (signIn) return `${signIn} · ${app}`;
  if (task) return `#${task.id} ${cutTitle(task.title)} · ${task.view || view || app}`;
  return [view, done, app].filter(Boolean).join(' · ');
}

// What the client search reads (TT-28, UX round 1 F4): the title, the label,
// the board's name and the names of the assignees and the creator, so typing
// a person's name becomes the person filter and a board's name finds its
// tasks on My tasks. `boardName` turns the slug into the name people read;
// descriptions and comments are not in the list payload (TT-21 searches them
// on the server).
export function searchText(task, { boardName = () => '' } = {}) {
  const people = [...(task.assignees || []), task.creator].filter(Boolean).map((person) => person.name || '');
  return [task.title, task.label, boardName(task.board), ...people].filter(Boolean).join('\n');
}

// Case-insensitive substring over `searchText` (the search filter).
export function matchesSearch(task, needle, options) {
  const q = String(needle || '').trim().toLocaleLowerCase();
  if (!q) return true;
  return searchText(task, options).toLocaleLowerCase().includes(q);
}

// The comment box after a comment went out (TT-33 B1, external review U1):
// only the text that was sent leaves; what was typed while it travelled stays,
// wherever it was typed (review S4: before it, after it, around it, or as one
// run inside it). `now` is the box's text when the answer came, `sent` what
// was sent then. A box whose sent part was itself edited (a letter changed or
// deleted), or that holds the sent text twice away from its ends, keeps
// everything: nothing typed is ever lost.
export function remainingDraft(now, sent) {
  const text = String(now || '');
  const gone = String(sent || '');
  if (!gone) return text;
  if (text === gone) return '';
  let at = -1;
  if (text.startsWith(gone)) at = 0;
  else if (text.endsWith(gone)) at = text.length - gone.length;
  else if (text.indexOf(gone) !== -1 && text.indexOf(gone) === text.lastIndexOf(gone)) at = text.indexOf(gone);
  if (at !== -1) return joinAround(text.slice(0, at), text.slice(at + gone.length));
  // One run typed inside the sent text: the text keeps the sent one's head and tail around it.
  const most = Math.min(text.length, gone.length);
  let head = 0;
  while (head < most && text[head] === gone[head]) head += 1;
  let tail = 0;
  while (tail < most - head && text[text.length - 1 - tail] === gone[gone.length - 1 - tail]) tail += 1;
  if (text.length > gone.length && head + tail === gone.length) return text.slice(head, text.length - tail).trim();
  return text;
}

// A create row after its task was created (TT-54, the external review's
// re-assessment): only what was sent leaves, as in the comment box. The row is
// never locked, so the person may type the next title or pick the next task's
// people while this one saves. `now` is the row's draft when the answer came,
// `sent` a copy of it taken at the send; the result is the fields to assign:
// the title keeps what was typed since (remainingDraft), the people, the date
// and the label are emptied only while they still are what was sent.
export function draftAfterCreate(now, sent) {
  const next = { title: remainingDraft(now.title, sent.title) };
  const people = now.assignees || [];
  const sentPeople = sent.assignees || [];
  if (people.length === sentPeople.length && people.every((id, i) => id === sentPeople[i])) next.assignees = [];
  if ((now.deadline || '') === (sent.deadline || '')) next.deadline = '';
  if ((now.label || '') === (sent.label || '')) next.label = '';
  return next;
}

// What was typed before and after the sent text, with one gap of the
// person's own whitespace between them.
function joinAround(before, after) {
  const left = before.replace(/\s+$/, '');
  const right = after.replace(/^\s+/, '');
  if (!left || !right) return left || right;
  return left + (before.slice(left.length) || after.slice(0, after.length - right.length)) + right;
}

// "Updated N min ago · no connection" (TT-33 B4, external review U4): the
// whole minutes since the list was last read, for a poll that failed.
export function minutesSince(then, now = Date.now()) {
  if (!Number.isFinite(then) || !Number.isFinite(now)) return null;
  return Math.max(0, Math.floor((now - then) / 60000));
}

// The people menu's filter field (TT-33, UX round 2 F7: "typing «Myr» did not
// filter"): a person matches when the typed text starts their first name,
// their surname (any word of the name), the whole name, the name the board
// shows (`label`, "Anna Kh.") or their @username, case-insensitively; a
// leading "@" is ignored. An empty field matches everyone. TT-35: a word is
// also a run of letters and digits, as the MCP's resolver reads a name, so
// `Alexandra "Sasha"` is found by "sasha" (the mention typeahead's @sasha).
export function peopleMatch(person, text, label = '') {
  const q = String(text || '').trim().replace(/^@/, '').toLocaleLowerCase();
  if (!q) return true;
  const name = String((person && person.name) || '');
  const runs = name.match(/[\p{L}\p{N}]+/gu) || [];
  const candidates = [...words(name), ...runs, name, label, (person && person.username) || ''];
  return candidates.some((word) => String(word).toLocaleLowerCase().startsWith(q));
}

// A key inside a menu (TT-33, F7): the index the focus moves to among `n`
// options from `index` (-1 = none yet): Down / Up with wrap, Home / End to
// the first / the last; null for any other key.
export function stepIndex(n, index, key) {
  if (!n) return null;
  if (key === 'ArrowDown') return index < 0 ? 0 : (index + 1) % n;
  if (key === 'ArrowUp') return index <= 0 ? n - 1 : index - 1;
  if (key === 'Home') return 0;
  if (key === 'End') return n - 1;
  return null;
}

// TT-69 (UX round 3, F5b: rows had no Up / Down): where Up (`step` -1) or Down (+1)
// on the row title at `at` of `count` titles on the screen moves the focus: the
// title `at + step`, 'create' (the create row's title) past the last one, null
// before the first one (it stays).
export function titleStep(count, at, step) {
  if (at < 0 || at >= count) return null;
  const next = at + step;
  if (next >= 0 && next < count) return next;
  return next >= count ? 'create' : null;
}

// TT-69 (UX round 3, F4b): the chip whose "x" takes the focus after the chip at
// `at` left a list that now holds `count` chips: the next one (it moved into that
// place), else the previous one, else null (the list's "+").
export function removeFocus(count, at) {
  if (at >= 0 && at < count) return at;
  if (at - 1 >= 0 && at - 1 < count) return at - 1;
  return count > 0 && at < 0 ? 0 : null;
}

// The calendar date (local time) of an ISO timestamp, as "YYYY-MM-DD": the
// Done tab shows the day a task was closed (`closed_at`, UTC on the wire).
export function dateOfStamp(timestamp) {
  const when = new Date(timestamp);
  if (Number.isNaN(when.getTime())) return '';
  return todayIso(when);
}

// Whole days from one ISO date to another (negative when `to` is earlier); null when either is not a date.
export function daysBetween(from, to) {
  const a = /^(\d{4})-(\d{2})-(\d{2})$/.exec(String(from || ''));
  const b = /^(\d{4})-(\d{2})-(\d{2})$/.exec(String(to || ''));
  if (!a || !b) return null;
  const day = (m) => Date.UTC(Number(m[1]), Number(m[2]) - 1, Number(m[3]));
  return Math.round((day(b) - day(a)) / 86400000);
}

// Whole days from today to an ISO date (negative in the past); null when it is not a date.
export function daysFromToday(iso, now = new Date()) {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(String(iso || ''));
  if (!match) return null;
  const target = Date.UTC(Number(match[1]), Number(match[2]) - 1, Number(match[3]));
  const today = Date.UTC(now.getFullYear(), now.getMonth(), now.getDate());
  return Math.round((target - today) / 86400000);
}

// The weekday of an ISO date, Monday = 1 .. Sunday = 7 (the calendar dictionary's numbering).
export function weekdayOf(iso) {
  const [y, m, d] = String(iso || '').split('-').map(Number);
  if (!y || !m || !d) return 0;
  return ((new Date(y, m - 1, d).getDay() + 6) % 7) + 1;
}

// Latin transliteration digraphs that make a surname "initial" readable:
// Kovalenko -> "Ko.", Shevchenko -> "Sh.".
const DIGRAPHS = ['kh', 'sh', 'ch', 'zh', 'ts'];

export function surnameInitial(word) {
  const letters = Array.from(String(word || ''));
  if (!letters.length) return '';
  if (letters.length > 1 && DIGRAPHS.includes(`${letters[0]}${letters[1]}`.toLowerCase())) {
    return `${letters[0].toUpperCase()}${letters[1].toLowerCase()}`;
  }
  return letters[0].toUpperCase();
}

// How each person is called on the board: the first name, or, when two users
// share a first name, the first name + the surname's initial ("Anna Kh." /
// "Anna Sh."); the full name when even that collides.
export function nameLabels(users) {
  const groups = new Map();
  for (const user of users || []) {
    const key = shortName(user.name).toLocaleLowerCase();
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(user);
  }
  const labels = {};
  for (const group of groups.values()) {
    if (group.length === 1) {
      labels[group[0].id] = shortName(group[0].name);
      continue;
    }
    const draft = group.map((user) => {
      const parts = words(user.name);
      if (parts.length < 2) {
        return [user, user.username ? `${parts[0] || user.name} @${user.username}` : user.name];
      }
      return [user, `${parts[0]} ${surnameInitial(parts[parts.length - 1])}.`];
    });
    const seen = new Map();
    for (const [, label] of draft) seen.set(label, (seen.get(label) || 0) + 1);
    for (const [user, label] of draft) labels[user.id] = seen.get(label) > 1 ? user.name : label;
  }
  return labels;
}
