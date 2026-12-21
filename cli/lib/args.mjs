// tasks CLI: the arguments: task ids, the description, a title, words or a comment's text
// from a file, the assignees (WHO).

import { readFileSync } from 'node:fs';

import { ApiError, UsageError } from './errors.mjs';
import { table } from './format.mjs';

// ------------------------------------------------------------ arg helpers

// TT-68 (item 9): a task as a person pastes it, wherever a task ID is taken: the id
// (19), #19, ?task=19, or the dashboard's link URL/?board=general&task=19 (any order of
// the query, a #fragment ignored): the id is the one of `task=`. The host of a full link
// is kept, so the run can say when the link is not the server this CLI talks to.
const TASK_SHAPES = 'a positive integer, #ID, ?task=ID or a task link URL/?task=ID';
const linkHosts = [];

function taskDigits(text) {
  if (/^#?[0-9]+$/.test(text)) return text.replace(/^#/, '');
  const at = text.indexOf('?');
  if (at === -1) return null;
  const values = new URLSearchParams(text.slice(at + 1).split('#')[0]).getAll('task');
  if (values.length !== 1 || !/^[0-9]+$/.test(values[0])) return null;
  if (at > 0) {
    try {
      linkHosts.push(new URL(text).host);
    } catch {
      // a path without a host (/?task=19): nothing to compare
    }
  }
  return values[0];
}

function parseId(raw) {
  const digits = taskDigits(String(raw).trim());
  if (digits === null || !/^[1-9][0-9]*$/.test(digits)) throw new UsageError(`task ID must be ${TASK_SHAPES}, got "${raw}"`);
  const id = Number(digits);
  if (!Number.isSafeInteger(id)) throw new UsageError(`task ID ${digits} is too large (max ${Number.MAX_SAFE_INTEGER})`);
  return id;
}

// The lines for the task links of this run that point at another server than `url`
// (the configured one): the id is taken all the same.
function linkNotes(url) {
  let own;
  try {
    own = new URL(url).host;
  } catch {
    return [];
  }
  const foreign = [...new Set(linkHosts)].filter((host) => host && host !== own);
  return foreign.map((host) => `note: the link points at ${host}, this kit talks to ${url}`);
}

function readDescription(values) {
  const inline = values.description;
  const file = values['description-file'];
  if (inline !== undefined && file !== undefined) {
    throw new UsageError('use either --description or --description-file, not both');
  }
  if (inline !== undefined) return inline;
  if (file === undefined) return undefined;
  let text;
  try {
    text = readFileSync(file === '-' ? 0 : file, 'utf8');
  } catch (err) {
    throw new UsageError(`cannot read description file "${file}": ${err.message}`);
  }
  return text.replace(/^\uFEFF/, '').replace(/(\r?\n)+$/, '');
}

// One flag of a run reads stdin ("-"): the first would take it all and the next read
// nothing (an update would empty the description). `flags`: the ones that take "-".
function oneStdin(values, flags) {
  const readers = flags.filter((flag) => values[flag] === '-');
  if (readers.length > 1) {
    throw new UsageError(`only one flag can read stdin ("-"): ${readers.map((flag) => `--${flag}`).join(' and ')} both say "-"`);
  }
}

// A title or the search words from a UTF-8 file (`--title-file`, `--q-file`; "-" = stdin),
// for a shell that garbles Cyrillic on the command line: the file's text, trimmed, one
// line; an empty file or one of several lines is a usage error. `inline` is the same text
// given the usual way (TITLE, --title, WORDS, --q): never both. Undefined when neither.
function readLine(inline, file, inlineName, fileFlag) {
  if (inline !== undefined && file !== undefined) throw new UsageError(`use either ${inlineName} or ${fileFlag}, not both`);
  if (file === undefined) return inline;
  let text;
  try {
    text = readFileSync(file === '-' ? 0 : file, 'utf8');
  } catch (err) {
    throw new UsageError(`cannot read ${fileFlag} "${file}": ${err.message}`);
  }
  const line = text.replace(/^\uFEFF/, '').trim();
  if (line === '') throw new UsageError(`${fileFlag} "${file}" is empty: put the text on one line`);
  if (/[\r\n\u2028\u2029]/.test(line)) throw new UsageError(`${fileFlag} "${file}" holds more than one line: put the text on one line`);
  return line;
}

// A comment's TEXT from a UTF-8 file (`--text-file`; "-" = stdin), for a shell that
// garbles Cyrillic: the whole file, every line as written, a BOM and one trailing newline
// dropped (what `comment ID TEXT` would send); an empty or blank file is a usage error.
// `inline` is the text given the usual way (TEXT): never both. Undefined when neither.
function readText(inline, file, inlineName, fileFlag) {
  if (inline !== undefined && file !== undefined) throw new UsageError(`use either ${inlineName} or ${fileFlag}, not both`);
  if (file === undefined) return inline;
  let text;
  try {
    text = readFileSync(file === '-' ? 0 : file, 'utf8');
  } catch (err) {
    throw new UsageError(`cannot read ${fileFlag} "${file}": ${err.message}`);
  }
  text = text.replace(/^\uFEFF/, '').replace(/\r?\n$/, '');
  if (text.trim() === '') throw new UsageError(`${fileFlag} "${file}" is empty: put the text in it`);
  return text;
}

function candidateList(users) {
  if (users.length === 0) return '\n  (nobody can be assigned yet)';
  return `\n${table(
    ['ID', 'USERNAME', 'NAME'],
    users.map((u) => [u.id, u.username ? `@${u.username}` : null, u.name]),
    '  ',
  )}`;
}

// --assignee WHO[,WHO...] or "none", checked before config and before any
// request. Returns [] for "none" (the list is cleared), else one entry per
// WHO: an integer id (sent as is, the server validates it) or a text that
// resolveAssignees() looks up.
function parseAssignees(raw) {
  const whole = raw.trim();
  if (whole === 'none') return [];
  const entries = whole.split(',').map((who) => who.trim());
  return entries.map((who) => {
    if (who === '' || who === '@') {
      if (entries.length === 1) throw new UsageError('--assignee needs a value: @username, a user id, or a name');
      throw new UsageError(`--assignee "${raw}" has an empty entry: put @username, a user id, or a name between the commas`);
    }
    if (who === 'none') throw new UsageError('--assignee none clears the list and cannot be combined with people');
    if (!/^[0-9]+$/.test(who)) return who;
    const id = Number(who);
    if (!Number.isSafeInteger(id)) throw new UsageError(`user id ${who} is too large (max ${Number.MAX_SAFE_INTEGER})`);
    return id;
  });
}

// --blocked-by ID[,ID...] or "none" (TT-77): the whole list of the tasks to finish first,
// each as a task ID is taken (19, #19, a task link), duplicates collapsed; [] for "none".
// Checked before config and any request; the server refuses itself, a loop, over 10.
function parseBlockedBy(raw) {
  const whole = raw.trim();
  if (whole === 'none') return [];
  const entries = whole.split(',').map((id) => id.trim());
  if (entries.includes('')) throw new UsageError(`--blocked-by "${raw}" has an empty entry: task IDs separated by commas, or none`);
  if (entries.includes('none')) throw new UsageError('--blocked-by none clears the list and cannot be combined with task IDs');
  return [...new Set(entries.map(parseId))];
}

// --user WHO (load, TT-57): one person, named as --assignee names one; an id is
// taken as it is, a text is looked up by resolvePerson() (one GET /api/users).
function parseWho(raw, flag = '--user') {
  const who = raw.trim();
  if (who === '' || who === '@') throw new UsageError(`${flag} needs a value: @username, a user id, or a name`);
  if (who.includes(',')) throw new UsageError(`${flag} takes one person: @username, a user id, or a name`);
  if (!/^[0-9]+$/.test(who)) return who;
  const id = Number(who);
  if (!Number.isSafeInteger(id)) throw new UsageError(`user id ${who} is too large (max ${Number.MAX_SAFE_INTEGER})`);
  return id;
}

async function resolvePerson(ctx, entry) {
  return typeof entry === 'number' ? entry : resolveWho(ctx, entry);
}

// The ids for assignee_ids, in the order given, duplicates collapsed. Names
// cost one GET /api/users for the whole list; ids alone cost nothing.
async function resolveAssignees(ctx, entries) {
  const ids = [];
  for (const entry of entries) ids.push(typeof entry === 'number' ? entry : await resolveWho(ctx, entry));
  return [...new Set(ids)];
}

// The words a name is found by (TT-60): split at spaces and at anything that
// is not a letter or a digit, so `Kateryna "Katia"` has the word "katia".
function nameWords(name) {
  const lower = name.toLowerCase();
  return new Set([...lower.split(/\s+/), ...(lower.match(/[\p{L}\p{N}]+/gu) || [])]);
}

// The name match: a case-insensitive prefix of the name, else of a word in it.
function byName(users, wanted) {
  const named = users.filter((u) => typeof u.name === 'string');
  const hits = named.filter((u) => u.name.toLowerCase().startsWith(wanted));
  if (hits.length) return hits;
  return named.filter((u) => [...nameWords(u.name)].some((word) => word.startsWith(wanted)));
}

function byUsername(users, wanted) {
  return wanted ? users.filter((u) => typeof u.username === 'string' && u.username.toLowerCase() === wanted) : [];
}

// TT-60: a teammate who cannot be given a task (they left the team; the server
// lists nobody else, review MF1): the server's own words for why, as its refusal of
// the id would put them (exit 1, like any unknown_assignee).
function whyNot(others) {
  const reasons = others.slice(0, 3).map((u) => (typeof u.reason === 'string' ? u.reason : `${u.name} cannot be assigned`));
  return new ApiError('unknown_assignee', reasons.join('; '));
}

// WHO: `me` (any case) is the caller (TT-57 review MF1: it used to be read as
// the start of a name, so it found "Melnyk"); @username (exact, case-insensitive);
// an @name that is nobody's username is looked up as a name (TT-60: `@Katia`); a
// name is a case-insensitive prefix of the name, else of a word in it; among
// several prefix matches a single exact name match wins. A WHO that finds only
// someone who cannot be assigned answers why (the `unassignable` list of GET
// /api/users), never "nobody".
async function resolveWho(ctx, who) {
  if (who.toLowerCase() === 'me') return (await ctx.me()).id;
  const users = await ctx.users();
  const others = await ctx.unassignable();
  const at = who.startsWith('@');
  const wanted = (at ? who.slice(1) : who).toLowerCase();
  if (at) {
    const hits = byUsername(users, wanted);
    if (hits.length === 1) return hits[0].id;
    if (hits.length > 1) throw new UsageError(`${who} matches ${hits.length} users; candidates:${candidateList(hits)}`);
    const gone = byUsername(others, wanted);
    if (gone.length) throw whyNot(gone);
  }
  const hits = byName(users, wanted);
  if (hits.length === 1) return hits[0].id;
  const exact = hits.filter((u) => u.name.toLowerCase() === wanted);
  if (exact.length === 1) return exact[0].id;
  if (hits.length === 0) {
    const gone = byName(others, wanted);
    if (gone.length) throw whyNot(gone);
    const what = at ? `with username ${who} or a name starting with "${who.slice(1)}"` : `whose name starts with "${who}"`;
    throw new UsageError(`nobody in the team ${what}; candidates:${candidateList(users)}`);
  }
  throw new UsageError(`"${who}" matches ${hits.length} users, pick one; candidates:${candidateList(hits)}`);
}

// --by WHO (find, TT-21): a name looked up among everyone the tracker names, the people a
// task can go to AND the teammates who left (their old texts are what find is for), with
// resolveWho's name match; @username, an id and `me` go to the server as they are.
async function resolveAuthor(ctx, who) {
  const people = [...(await ctx.users()), ...(await ctx.unassignable())].filter((u) => typeof u.name === 'string');
  const wanted = who.toLowerCase();
  const hits = byName(people, wanted);
  if (hits.length === 1) return hits[0].id;
  const exact = hits.filter((u) => u.name.toLowerCase() === wanted);
  if (exact.length === 1) return exact[0].id;
  if (hits.length === 0) throw new UsageError(`nobody in the team whose name starts with "${who}"; candidates:${candidateList(people)}`);
  throw new UsageError(`"${who}" matches ${hits.length} people, pick one; candidates:${candidateList(hits)}`);
}

export {
  linkNotes,
  oneStdin,
  parseAssignees,
  parseBlockedBy,
  parseId,
  parseWho,
  readDescription,
  readLine,
  readText,
  resolveAssignees,
  resolveAuthor,
  resolvePerson,
};
