// Three dictionaries, one lookup. Every UI string goes through translate();
// a key missing in UK / RU falls back to EN, a key missing everywhere shows
// itself (so a typo is visible, not silent).
import en from '../i18n/en.js';
import ru from '../i18n/ru.js';
import uk from '../i18n/uk.js';
import { dateOfStamp, daysBetween, daysFromToday, formatDate, formatDateFull, formatStamp, interpolate, joinNames, weekdayOf } from './format.js';
import { retryMinutes } from './prefs.js';
import { isClosed } from './statuses.js';

export const DICTIONARIES = { en, uk, ru };
export const LANGS = ['en', 'uk', 'ru'];

export function isLang(value) {
  return LANGS.includes(value);
}

// Stored choice first, then the browser's languages, EN as the fallback.
export function detectLang(stored, browserLangs) {
  if (isLang(stored)) return stored;
  for (const tag of browserLangs || []) {
    const base = String(tag).toLowerCase().split('-')[0];
    if (isLang(base)) return base;
  }
  return 'en';
}

// The language a signed-in page opens in (TT-25, owner): the person's choice
// stored with the bot (`/api/me` -> `lang`, TT-24) wins; then an earlier
// choice made in this browser; then the server's own guess
// (`effective_lang`, Telegram's language); then the browser's languages; EN.
// A missing key in UK falls back to EN, never to RU (translate below).
export function initialLang(me, stored, browserLangs) {
  if (me && isLang(me.lang)) return me.lang;
  if (isLang(stored)) return stored;
  if (me && isLang(me.effective_lang)) return me.effective_lang;
  return detectLang(null, browserLangs);
}

const PLURAL_LOCALES = { en: 'en', uk: 'uk', ru: 'ru' };

// The plural form of `key` for n: `${key}.one|few|many|other` in the language,
// falling back to `.other`, then `.many`, then the EN entries.
export function translatePlural(lang, key, n, vars) {
  const rule = new Intl.PluralRules(PLURAL_LOCALES[lang] || 'en').select(n);
  const pick = (dict) =>
    [rule, 'other', 'many'].map((form) => dict[`${key}.${form}`]).find((text) => text !== undefined);
  const text = pick(DICTIONARIES[lang] || en) ?? pick(en) ?? key;
  return interpolate(text, { n, ...vars });
}

// Whether a key exists (in EN, the fallback every language shares).
export function hasKey(key) {
  return key in en;
}

export function translate(lang, key, vars) {
  const dict = DICTIONARIES[lang] || en;
  // TT-38a: a status the team added has one name, shown as typed in every language:
  // its missing `status.<name>` reads `<name>` (never the key, never interpolated).
  if (!(key in dict) && !(key in en) && key.startsWith('status.')) return key.slice('status.'.length);
  const text = key in dict ? dict[key] : key in en ? en[key] : key;
  return interpolate(text, vars);
}

// The tooltip of a date (TT-28, UX round 1 F17; Monday's "Завтра" / "Просрочено
// на 5 дн." in the icon's tooltip): the weekday, the full date and the distance
// from today in the UI's language: "Fri, 02.10.2026 · in 9 days", "today",
// "tomorrow", "overdue by 4 days". `now` is the day the distance is counted
// from; `distance: false` leaves it out (a finished task's deadline is not
// overdue any more; the Done tab's cell says how late instead, `lateWords`).
export function describeDate(lang, iso, now = new Date(), { distance: withDistance = true } = {}) {
  const days = daysFromToday(iso, now);
  if (days === null) return '';
  const weekday = translate(lang, `cal.wd.${weekdayOf(iso)}`);
  if (!withDistance) return `${weekday}, ${formatDateFull(iso)}`;
  let distance;
  if (days === 0) distance = translate(lang, 'date.today');
  else if (days === 1) distance = translate(lang, 'date.tomorrow');
  else if (days > 1) distance = translatePlural(lang, 'date.in', days);
  else distance = translatePlural(lang, 'date.overdue', -days);
  return `${weekday}, ${formatDateFull(iso)} · ${distance}`;
}

// The Done tab says how late in words (TT-56, round 2 fork B: three of four
// read the struck deadline as "cancelled"): "3 days late" / "на 3 дні
// пізніше" after the closing day in the deadline cell, when the local day it
// was closed (`closedOn`, ISO) is after the deadline; '' when it was met (the
// deadline day itself is on time) or either day is missing.
export function lateWords(lang, deadline, closedOn) {
  const late = daysBetween(deadline, closedOn);
  return late !== null && late > 0 ? translatePlural(lang, 'date.late', late) : '';
}

// A Done task's deadline in the drawer says whether it was met (TT-33, UX
// round 2 F9: the struck date read as "cancelled" to three of four): "done 1
// day late" when the local day it was closed is after the deadline (`late`,
// drawn in the overdue colour), else "done on time"; null for a task that is
// not Done, has no deadline or no closing time.
export function doneWords(lang, task) {
  if (!task || task.status !== 'Done' || !task.deadline || !task.closed_at) return null;
  const late = daysBetween(task.deadline, dateOfStamp(task.closed_at));
  if (late === null) return null;
  if (late > 0) return { late: true, text: translatePlural(lang, 'late.days', late) };
  return { late: false, text: translate(lang, 'late.onTime') };
}

// The delete dialog's second ask (TT-63, R2): the family changed between the dialog and
// its Delete (the server's 409 `confirm_stale`), nothing was deleted, and the dialog says
// what would go now before it asks again: "Changed meanwhile: now 2 subtasks and 1 comment
// would go with it." `now` is the server's { subtasks, comments }. Review S1: only a count
// above zero is named (the first ask never speaks of comments, so "and 0 comments" would
// read as news), the verb agreeing with it; both at zero: nothing else would go. The
// Ukrainian "and" follows the word before it: "й" after a vowel ("2 підзадачі й 1
// коментар"), "і" after "підзадач", so `dialog.and` is a plural of the subtasks' count and
// `dialog.andComments` of the comments'. TT-20b: the family's files too ("2 subtasks, 1
// comment and 3 files"; `now.files`).
const FAMILY_PARTS = [
  ['subtasks', 'dialog.nSubtasks', 'dialog.changedSubtasks', 'dialog.and'],
  ['comments', 'dialog.nComments', 'dialog.changedComments', 'dialog.andComments'],
  ['files', 'dialog.nFiles', 'dialog.changedFiles', null],
];

export function deleteChanged(lang, now) {
  const parts = FAMILY_PARTS.map(([key, noun, alone, and]) => ({ n: (now && now[key]) || 0, noun, alone, and })).filter((part) => part.n);
  if (!parts.length) return translate(lang, 'dialog.changedAlone');
  if (parts.length === 1) return translatePlural(lang, parts[0].alone, parts[0].n);
  const words = parts.map((part) => translatePlural(lang, part.noun, part.n));
  const before = parts[parts.length - 2];
  const list = `${words.slice(0, -1).join(', ')} ${translatePlural(lang, before.and, before.n)} ${words[words.length - 1]}`;
  return translate(lang, 'dialog.changedFamily', { list });
}

// TT-20b: the delete dialog's question: the task, its subtasks (a parent's) and the family's
// files ("Delete #12 Title, its 2 subtasks and 3 files? This cannot be undone."); the first
// ask never names the comments (TT-63).
export function deleteQuestion(lang, task, subtasks, files) {
  const vars = { id: task.id, title: task.title };
  if (subtasks && files) {
    return translate(lang, 'dialog.deleteAll', {
      ...vars,
      subtasks: translatePlural(lang, 'dialog.itsSubtasks', subtasks),
      and: translatePlural(lang, 'dialog.and', subtasks),
      files: translatePlural(lang, 'dialog.nFiles', files),
    });
  }
  if (subtasks) return translatePlural(lang, 'dialog.deleteFamily', subtasks, vars);
  if (files) return translatePlural(lang, 'dialog.deleteFiles', files, vars);
  return translate(lang, 'dialog.delete', vars);
}

// TT-95: the dialog's quiet line under the counts: the open tasks that wait for this one
// (the drawer's `blocks`; a status that closes left out, by `statuses` or the store's list),
// which the delete unblocks: "#19 Landing and #20 Launch wait for this task: the delete
// unblocks them."; '' when none waits. One or several by the count (a list of 21 is not "one").
export function deleteWaiting(lang, task, statuses) {
  const open = ((task && task.blocks) || []).filter((item) => !isClosed(item.status, statuses));
  if (!open.length) return '';
  const tasks = joinNames(open.map((item) => `#${item.id} ${item.title}`), translate(lang, 'event.and'));
  return translate(lang, open.length === 1 ? 'dialog.waitsOne' : 'dialog.waitsMany', { tasks });
}

// ---------------------------------------------------------------- the history (TT-33, F8)

// The drawer's history speaks in sentences (owner, 2026-09-24 ~05:10: "X
// assigned this task to Y; Y removed themselves and assigned Z"): one
// sentence per change, the present tense in UK / RU (gender-free: "Taras
// знімає себе і передає задачу Anna", never "зняв(ла)"), the past in EN.
// The events are folded first (`foldEvents`): consecutive `assigned` events of
// one person within HISTORY_FOLD_MS are one change (round 2: a hand-over came
// as two events ten seconds apart, "у виконавці: Anna" then "з виконавців:
// Taras"), and a `created` followed within that window by its creator's
// `assigned` is the creation line ("Anna створює задачу і призначає: Taras").
// TT-69 (UX round 3, F7 / F8): in uk / ru every name slot is a list after a
// colon, in the nominative (a teammate renamed in Cyrillic reads right: "Юля",
// never declined); a `mentioned` event folds into the comment it came with (the
// same actor, `payload.ref_id` the comment's id) or into a description edit of
// the same second ("коментує і згадує: Alexandra"); an edit of one field says
// the new value; consecutive status changes of one person, each within the
// window of the previous, are one line with the last status and time, and none
// when the status came back to where it started (a Done and its Undo).
export const HISTORY_FOLD_MS = 120000;
// A description's `mentioned` events come with its `updated` event, in the same second.
const SAME_WRITE_MS = 1000;

function sameActor(a, b) {
  return Boolean(a.actor && b.actor && a.actor.id === b.actor.id);
}

function soonAfter(a, b, windowMs) {
  const t0 = Date.parse(a.created_at);
  const t1 = Date.parse(b.created_at);
  return Number.isFinite(t0) && Number.isFinite(t1) && t1 >= t0 && t1 - t0 <= windowMs;
}

// One assignment applied to a change in progress (the contract's "added =
// the union minus the names removed later, removed = the union minus the
// names added later", read as the net change: the server lists a name as
// added only when it was not on the task and as removed only when it was):
// a name removed and added back inside the fold is no change, and neither is
// a name added and removed again.
function applyAssignment(change, payload) {
  for (const id of (payload && payload.added) || []) {
    if (change.removed.has(id)) change.removed.delete(id);
    else change.added.add(id);
  }
  for (const id of (payload && payload.removed) || []) {
    if (change.added.has(id)) change.added.delete(id);
    else change.removed.add(id);
  }
}

// Whether a `mentioned` event belongs to the change before it (TT-69, F7b): the same
// actor's comment it names (kind `comment`, `ref_id` the comment's id), or the same
// actor's description edit of the same second (kind `task`).
function mentionOf(last, event) {
  const payload = event.payload || {};
  if (!last || !sameActor(last, event)) return false;
  if (last.type === 'comment_added') return payload.kind === 'comment' && (last.payload || {}).comment_id === payload.ref_id;
  if (last.type === 'updated') return payload.kind === 'task' && ((last.payload || {}).fields || []).includes('description') && soonAfter(last, event, SAME_WRITE_MS);
  return false;
}

// The events with the folds applied: every `created` and `assigned` carries a
// `change` ({ added, removed } as Sets of user ids, in the order they came),
// and the time of the last event folded into it; a comment or a description edit
// carries `mentioned` (the user ids its `mentioned` events name); a status line
// carries the first change's `from` and the last one's `to` (TT-69).
export function foldEvents(events, windowMs = HISTORY_FOLD_MS) {
  const out = [];
  for (const event of events || []) {
    const last = out[out.length - 1];
    if (event.type === 'assigned' && last && (last.type === 'assigned' || last.type === 'created') && sameActor(last, event) && soonAfter(last, event, windowMs)) {
      applyAssignment(last.change, event.payload);
      last.created_at = event.created_at;
      continue;
    }
    if (event.type === 'mentioned' && mentionOf(last, event)) {
      const id = (event.payload || {}).user_id;
      if (id !== undefined && id !== null && !last.mentioned.includes(id)) last.mentioned.push(id);
      continue;
    }
    if (event.type === 'status_changed' && last && last.type === 'status_changed' && sameActor(last, event) && soonAfter(last, event, windowMs)) {
      last.payload = { ...last.payload, to: (event.payload || {}).to };
      last.created_at = event.created_at;
      continue;
    }
    const entry = { ...event };
    if (event.type === 'comment_added' || event.type === 'updated') entry.mentioned = [];
    if (event.type === 'assigned' || event.type === 'created') {
      entry.change = { added: new Set(), removed: new Set() };
      if (event.type === 'assigned') applyAssignment(entry.change, event.payload);
    }
    out.push(entry);
  }
  return out;
}

// The sentence of one (folded) change; '' for an assignment that changed
// nothing. `names.person(person)` is the name a person carries on the board,
// `names.byId(id)` finds a user (or null). Choosing the assignment's line, in
// this order: the actor stepped off and added others (a hand-over), the actor
// joined and removed others (a take-over), others added and others removed
// (a reassignment), else added only or removed only (the self forms when the
// only name is the actor's).
export function describeEvent(lang, event, names, now = new Date()) {
  const tr = (key, vars) => translate(lang, key, vars);
  const actor = event.actor ? names.person(event.actor) : tr('event.someone');
  const me = event.actor ? event.actor.id : null;
  const payload = event.payload || {};
  const listed = (ids) =>
    joinNames(
      (ids || []).map((id) => {
        const user = names.byId(id);
        return user ? names.person(user) : `#${id}`;
      }),
      tr('event.and'),
    );
  const change = event.change || (event.type === 'assigned' ? foldEvents([event])[0].change : { added: new Set(), removed: new Set() });
  const added = [...change.added];
  const removed = [...change.removed];
  const addedOthers = added.filter((id) => id !== me);
  const removedOthers = removed.filter((id) => id !== me);
  switch (event.type) {
    case 'created': {
      if (!added.length) return tr('event.created', { actor });
      if (!addedOthers.length) return tr('event.createdSelf', { actor });
      if (!added.includes(me)) return tr('event.createdFor', { actor, names: listed(addedOthers) });
      return tr('event.createdSelfAnd', { actor, names: listed(addedOthers) });
    }
    case 'assigned': {
      if (removed.includes(me) && addedOthers.length) return tr('event.handOver', { actor, names: listed(addedOthers) });
      if (added.includes(me) && removedOthers.length) return tr('event.takeOver', { actor, names: listed(removedOthers) });
      if (addedOthers.length && removedOthers.length) return tr('event.reassigned', { actor, removed: listed(removedOthers), added: listed(addedOthers) });
      if (added.length) return added.length === 1 && added[0] === me ? tr('event.joined', { actor }) : tr('event.added', { actor, names: listed(added) });
      if (removed.length) return removed.length === 1 && removed[0] === me ? tr('event.left', { actor }) : tr('event.removed', { actor, names: listed(removed) });
      return '';
    }
    case 'status_changed':
      // TT-69 (F7d): a folded run of changes that came back to where it started says nothing.
      if (payload.from !== undefined && payload.from === payload.to) return '';
      return tr('event.status', { actor, status: tr(`status.${payload.to}`) });
    case 'comment_added':
      if (event.mentioned && event.mentioned.length) return tr('event.commentedMentioned', { actor, names: listed(event.mentioned) });
      return tr('event.commented', { actor });
    // TT-35: a mention is a Telegram message, not a change of the task: its
    // comment or its description edit carries it (TT-69, F7b: "коментує і
    // згадує: Alexandra"); one that came with nothing (a create's description)
    // says nothing.
    case 'mentioned':
      return '';
    case 'updated': {
      const fields = payload.fields || [];
      if (fields.length === 1 && fields[0] === 'description' && event.mentioned && event.mentioned.length) {
        return tr('event.describedMentioned', { actor, names: listed(event.mentioned) });
      }
      // TT-69 (F7c): one field changed says its new value (the deadline as the table shows it).
      const change = fields.length === 1 && payload.changes ? payload.changes[fields[0]] : null;
      if (change && fields[0] === 'deadline') return change.to ? tr('event.deadlineTo', { actor, date: formatDate(change.to, now) }) : tr('event.deadlineCleared', { actor });
      if (change && fields[0] === 'label') return change.to ? tr('event.labelTo', { actor, label: change.to }) : tr('event.labelCleared', { actor });
      if (change && fields[0] === 'title') return tr('event.renamed', { actor });
      return tr('event.updated', { actor, fields: fields.map((field) => tr(`field.${field}`)).join(', ') });
    }
    // TT-20a: files sent to the task (a comment's files are its comment's line), a file
    // deleted by a person, a file the full file space took.
    case 'attachment_added': {
      const names = payload.names || [];
      return tr(names.length === 1 ? 'event.fileAdded' : 'event.filesAdded', { actor, names: names.join(', ') });
    }
    case 'attachment_removed':
      if (payload.reason === 'evicted') return tr('event.fileEvicted', { name: payload.filename || '' });
      return tr('event.fileDeleted', { actor, name: payload.filename || '' });
    // TT-75: a Repeating task set Done came back as next week's copy; the same event on
    // both tasks, told apart by the task it is on. No actor: the Done's line names who.
    case 'repeated':
      if (event.task_id === payload.to_id) return tr('event.repeatedFrom', { id: payload.from_id });
      return tr('event.repeatedAs', { id: payload.to_id });
    default:
      return `${actor}: ${event.type}`;
  }
}

// The history's lines: the folded changes, each sentence then ` · ` and the
// time of its last event.
export function activityLines(lang, events, names, now = new Date()) {
  const lines = [];
  for (const entry of foldEvents(events)) {
    const text = describeEvent(lang, entry, names, now);
    if (text) lines.push(`${text} · ${formatStamp(entry.created_at, now)}`);
  }
  return lines;
}

// TT-69 (UX round 3, F8): who hears of a comment or a description just saved, from
// the server's answer (its `mentions` minus the ones named before and the writer):
// "Alexandra gets a message", "Alexandra and Taras get a message"; a teammate who has
// not opened the bot yet (`pending`) with TT-60's hint in brackets. '' for nobody.
export function hearsText(lang, people) {
  const list = people || [];
  if (!list.length) return '';
  const names = list.map((person) => (person.pending ? `${person.name} (${translate(lang, 'people.pending')})` : person.name));
  const joined = joinNames(names, translate(lang, 'event.and'));
  return list.length === 1 ? translate(lang, 'toast.hearsOne', { name: joined }) : translate(lang, 'toast.hearsMany', { names: joined });
}

// The wait a refused key names (TT-31; the sixth kit of the hour, TT-41): the server's Retry-After in
// whole minutes, in the person's language and plural; "try again later"
// when the header is missing.
export function retryAfterText(lang, seconds) {
  const minutes = retryMinutes(seconds);
  return minutes === null ? translate(lang, 'token.retryLater') : translatePlural(lang, 'token.retry', minutes);
}
