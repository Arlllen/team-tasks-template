// tasks CLI: the admin commands (TT-68): people, allow, approve, role, remove, over the
// /api/admin routes; TT-106: board add (POST /api/boards); TT-107: team show / set
// (GET / PUT /api/team). They act with an admin's token; with a member's the server answers
// 403 "admin role required" (exit 1). The main help does not list them (a member's help
// names no door it cannot open); "tasks <command> --help" has each.

import { request } from './api.mjs';
import { readText } from './args.mjs';
import { boardLink } from './commands_write.mjs';
import { kyivDay, kyivDayTime } from './dates.mjs';
import { UsageError } from './errors.mjs';
import { out, printJson, table } from './format.mjs';

const ROLES = ['admin', 'member'];
// The server's page of the trail: 1 to 200 acts (50 when --limit is left out).
const LOG_MAX = 200;

function parseLimit(raw) {
  const value = String(raw).trim();
  if (!/^[1-9][0-9]*$/.test(value) || Number(value) > LOG_MAX) {
    throw new UsageError(`--limit takes a whole number from 1 to ${LOG_MAX}, got "${raw}"`);
  }
  return Number(value);
}

function isObject(value) {
  return value !== null && typeof value === 'object' && !Array.isArray(value);
}

// "Alex K (#12)"; with the username: "Alex K (#12, @a_lex7)".
function who(person, withUsername = false) {
  if (!isObject(person)) return '?';
  const handle = withUsername && person.username ? `, @${person.username}` : '';
  return `${person.name ?? '?'} (#${person.id}${handle})`;
}

function counted(n, word) {
  return `${n} ${word}${n === 1 ? '' : 's'}`;
}

function listed(items) {
  if (items.length <= 1) return items.join('');
  return `${items.slice(0, -1).join(', ')} and ${items.at(-1)}`;
}

// ------------------------------------------------------------------- WHO

// WHO of approve / role / remove: a user id or @username (any case), found in GET
// /api/admin/people (everyone, strangers too); nobody or several: exit 2, nothing sent.
async function resolvePerson(ctx, raw) {
  const text = raw.trim();
  const byId = /^[1-9][0-9]*$/.test(text);
  if (!byId && !(text.startsWith('@') && text.length > 1)) {
    throw new UsageError(`WHO is a user id or @username, got "${raw}" (tasks people lists everyone)`);
  }
  const data = await request(ctx.config(), 'GET', '/api/admin/people');
  const everyone = isObject(data) && Array.isArray(data.people) ? data.people.filter(isObject) : [];
  const wanted = text.slice(1).toLowerCase();
  const hits = byId
    ? everyone.filter((p) => p.id === Number(text))
    : everyone.filter((p) => typeof p.username === 'string' && p.username.toLowerCase() === wanted);
  if (hits.length === 1) return hits[0];
  if (hits.length === 0) {
    const what = byId ? `with id ${text}` : `with username ${text}`;
    throw new UsageError(`nobody ${what} (tasks people lists everyone)`);
  }
  const rows = hits.map((p) => [p.id, `@${p.username}`, p.name, p.state]);
  throw new UsageError(`${text} is the username of ${hits.length} people; pick one by id:\n${table(['ID', 'USERNAME', 'NAME', 'STATE'], rows, '  ')}`);
}

// ------------------------------------------------------------------ people

const YES = (value) => (value ? 'yes' : 'no');

function peopleTable(everyone) {
  const waiting = everyone.filter((p) => p.waiting === true);
  const rest = everyone.filter((p) => p.waiting !== true);
  const ordered = [...waiting, ...rest];
  const rows = ordered.map((p) => [p.id, p.username ? `@${p.username}` : null, p.name, p.role, p.state, YES(p.in_bot), YES(p.allowlisted)]);
  const [head, ...lines] = table(['ID', 'USERNAME', 'NAME', 'ROLE', 'STATE', 'BOT', 'LIST'], rows).split('\n');
  const result = [head];
  ordered.forEach((p, i) => {
    result.push(lines[i]);
    // TT-102: a Microsoft account's email; one waiting may already be a teammate (--as).
    if (typeof p.email === 'string' && p.email) result.push(`  microsoft: ${p.email}`);
    if (p.waiting === true) {
      const as = p.in_bot !== true && p.email ? ` (or tasks approve ${p.id} --as @teammate)` : '';
      result.push(`  waiting: tasks approve ${p.id}${as}`);
    }
  });
  return result.join('\n');
}

function entriesTable(entries) {
  if (entries.length === 0) return 'allowlist: empty';
  const rows = entries.map((e) => [e.entry, isObject(e.added_by) ? e.added_by.name : e.note, kyivDay(e.created_at)]);
  return `allowlist:\n${table(['ENTRY', 'ADDED BY', 'ON'], rows, '  ')}`;
}

// One act of the trail: "25.09.2026 15:20 Olena Admin allowed @a_lex7 (created
// Alex K #12)".
function logLine(item) {
  const by = isObject(item.by) ? item.by.name : '?';
  const person = isObject(item.person) ? `${item.person.name} #${item.person.id}` : null;
  let what;
  if (item.type === 'allowed') {
    const notes = [];
    if (item.created && person) notes.push(`created ${person}`);
    if (item.admitted && person) notes.push(`${person} was waiting: let in`);
    if (item.restored && person) notes.push(`${person} is a teammate again`);
    if (item.added === false) notes.push('already on the list');
    what = `allowed ${item.entry ?? '?'}${notes.length ? ` (${notes.join('; ')})` : ''}`;
  } else if (item.type === 'approved') {
    const via = item.entry ? `, ${item.entry} ${item.added ? 'added' : 'on the list'}` : '';
    what = `approved ${person ?? '?'} (was ${item.from}${via})`;
  } else if (item.type === 'role_changed') {
    what = `made ${person ?? '?'} ${item.to} (was ${item.from})`;
  } else if (item.type === 'attached') {
    const email = item.email ? ` ${item.email}` : '';
    what = `moved the Microsoft account${email} onto ${person ?? '?'} (#${item.merged ?? '?'} taken out)`;
  } else if (item.type === 'team_page') {
    const door = item.via === 'key' ? 'with an API key' : 'on the website';
    what = item.cleared ? `cleared the team page ${door}` : `saved the team page ${door} (${item.bytes ?? '?'} bytes)`;
  } else if (item.type === 'removed') {
    const gone = Array.isArray(item.entries) && item.entries.length ? `; ${listed(item.entries)} left the allowlist` : '';
    what = `removed ${person ?? '?'} (was ${item.from}${gone})`;
  } else {
    what = `${item.type} ${person ?? ''}`.trim();
  }
  return `${kyivDayTime(item.at)} ${by} ${what}`;
}

// tasks people [--log [--limit N]]
async function cmdPeople(ctx) {
  const v = ctx.values;
  if (v.limit !== undefined && !v.log) throw new UsageError('--limit goes with --log (the number of acts shown)');
  if (v.log) {
    const query = new URLSearchParams();
    if (v.limit !== undefined) query.set('limit', String(parseLimit(v.limit)));
    const data = await request(ctx.config(), 'GET', '/api/admin/log', { query });
    if (ctx.json) return printJson(data);
    const items = isObject(data) && Array.isArray(data.log) ? data.log.filter(isObject) : [];
    return out(items.length ? items.map(logLine).join('\n') : 'no admin acts yet');
  }
  const data = await request(ctx.config(), 'GET', '/api/admin/people');
  if (ctx.json) return printJson(data);
  const everyone = isObject(data) && Array.isArray(data.people) ? data.people.filter(isObject) : [];
  const entries = isObject(data) && Array.isArray(data.allowlist) ? data.allowlist.filter(isObject) : [];
  out(`${everyone.length ? peopleTable(everyone) : 'nobody yet'}\n\n${entriesTable(entries)}`);
}

// ------------------------------------------------------------------- allow

// tasks allow ENTRY [--name NAME]. What the entry does for the person who holds it now
// (the review's MUST-FIX 1): nobody yet, or a teammate the entry binds, gets in at the
// first /start; a person already in is said so; one removed after opening the bot is
// NOT let in by an entry (the bot never re-activates a disabled account): approve is.
async function cmdAllow(ctx) {
  const entry = ctx.args[0];
  const body = { entry };
  if (ctx.values.name !== undefined) body.name = ctx.values.name;
  const data = await request(ctx.config(), 'POST', '/api/admin/allowlist', { body });
  if (ctx.json) return printJson(data);
  const shown = data.entry ?? entry;
  const person = isObject(data.person) ? data.person : null;
  const removedInBot = person !== null && person.state === 'disabled' && person.in_bot === true && !data.restored;
  const alreadyIn = person !== null && person.state === 'active' && !data.admitted;
  const when = shown.startsWith('@') ? 'at their first /start' : 'when they share this phone at their first /start';
  const gets = removedInBot || alreadyIn ? '' : `: they get in ${when}`;
  const lines = [data.added ? `added ${shown} to the allowlist${gets}` : `${shown} is already on the allowlist`];
  if (data.admitted) lines.push(`${who(person)} was waiting: in now${data.told ? ', told in Telegram' : ''}`);
  if (data.created) lines.push(`created ${who(person)}, pending: tasks can be assigned to them now`);
  if (data.restored) lines.push(`${who(person)} is a teammate again (pending until their first /start)`);
  if (removedInBot) {
    lines.push(`${who(person)} was removed after opening the bot: the entry does not let them in; tasks approve ${person.id} does`);
  }
  if (alreadyIn) lines.push(`${who(person)} is already in`);
  out(lines.join('\n'));
}

// ----------------------------------------------------------------- approve

// tasks approve WHO [--as TEAMMATE]
async function cmdApprove(ctx) {
  const person = await resolvePerson(ctx, ctx.args[0]);
  if (ctx.values.as !== undefined) {
    const teammate = await resolvePerson(ctx, ctx.values.as);
    const body = { user_id: person.id, as_user_id: teammate.id };
    const data = await request(ctx.config(), 'POST', '/api/admin/approve', { body });
    if (ctx.json) return printJson(data);
    const now = isObject(data.person) ? data.person : teammate;
    const email = isObject(data.person) && data.person.email ? ` ${data.person.email}` : '';
    return out(`the Microsoft account${email} is ${who(now)}'s now; ${who(person)} is taken out`);
  }
  const data = await request(ctx.config(), 'POST', '/api/admin/approve', { body: { user_id: person.id } });
  if (ctx.json) return printJson(data);
  const now = isObject(data.person) ? data.person : person;
  out(data.changed ? `${who(now)} is in now${data.told ? ', told in Telegram' : ''}` : `${who(now)} is already in`);
}

// -------------------------------------------------------------------- role

// tasks role WHO admin|member
async function cmdRole(ctx) {
  const role = ctx.args[1].trim().toLowerCase();
  if (!ROLES.includes(role)) throw new UsageError(`ROLE is admin or member, got "${ctx.args[1]}"`);
  const person = await resolvePerson(ctx, ctx.args[0]);
  const data = await request(ctx.config(), 'PATCH', `/api/admin/people/${person.id}`, { body: { role } });
  if (ctx.json) return printJson(data);
  const now = isObject(data.person) ? data.person : person;
  out(data.changed ? `${who(now)} is now ${role}` : `${who(now)} is already ${role}`);
}

// ------------------------------------------------------------------ remove

function envLine(data, person) {
  const held = Array.isArray(data.in_env) ? data.in_env : [];
  return held
    .map((name) => {
      const what = name === 'ALLOWED_USERNAMES' && person.username ? `@${person.username}` : 'their phone';
      return `${name} still holds ${what}: the next deploy puts the entry back; they stay out`;
    })
    .join('\n');
}

// tasks remove WHO [--yes]: without --yes the server's dry run, nothing changed, exit 2.
async function cmdRemove(ctx) {
  const person = await resolvePerson(ctx, ctx.args[0]);
  const cfg = ctx.config();
  if (!ctx.values.yes) {
    const dry = await request(cfg, 'POST', '/api/admin/remove', { body: { user_id: person.id, dry_run: true } });
    if (ctx.json) printJson(dry);
    const now = isObject(dry.person) ? dry.person : person;
    const entries = Array.isArray(dry.entries) ? dry.entries : [];
    const open = Number.isInteger(dry.open_tasks) ? dry.open_tasks : 0;
    let line;
    if (!dry.would_change) {
      line = `nothing changed: ${who(now)} is already out`;
    } else {
      const parts = ['their access and keys stop now'];
      if (entries.length) parts.push(`${listed(entries)} ${entries.length === 1 ? 'leaves' : 'leave'} the allowlist`);
      const keep = open === 1 ? 'keeps' : 'keep';
      parts.push(open ? `their ${counted(open, 'open task')} ${keep} them as an assignee` : 'no open task names them');
      line = `nothing changed: ${who(now, true)} would be taken out: ${parts.join(', ')}; to do it: tasks remove ${now.id} --yes`;
    }
    const env = envLine(dry, now);
    throw new UsageError(env ? `${line}\n${env}` : line);
  }
  const data = await request(cfg, 'POST', '/api/admin/remove', { body: { user_id: person.id } });
  if (ctx.json) return printJson(data);
  const now = isObject(data.person) ? data.person : person;
  if (!data.changed) return out(`${who(now)} was already out`);
  const removed = Array.isArray(data.entries_removed) ? data.entries_removed : [];
  const open = Number.isInteger(data.open_tasks) ? data.open_tasks : 0;
  const gone = removed.length ? `: ${listed(removed)} left the allowlist` : '';
  const still = open ? `; ${counted(open, 'open task')} still ${open === 1 ? 'names' : 'name'} them` : '';
  const env = envLine(data, now);
  out(`${who(now)} is out${gone}${still}${env ? `\n${env}` : ''}`);
}

// ------------------------------------------------------------------- board

// tasks board add NAME: a public board (TT-106); the server derives the slug.
async function cmdBoard(ctx) {
  const [action, name] = ctx.args;
  if (action !== 'add') throw new UsageError(`board takes add NAME, got "${action}"`);
  const cfg = ctx.config();
  const data = await request(cfg, 'POST', '/api/boards', { body: { name } });
  if (ctx.json) return printJson(data);
  out(`board ${data.name} created, slug ${data.slug}\n${boardLink(cfg, data.slug)}`);
}

// -------------------------------------------------------------------- team

function teamLine(page) {
  if (page.source === 'stored') {
    const by = isObject(page.updated_by) ? `, ${page.updated_by.name}` : '';
    return `team page: stored in the tracker (revision ${page.revision}${by}, ${kyivDayTime(page.updated_at)})`;
  }
  if (page.source === 'file') return `team page: the file ${page.file} (nothing stored in the tracker)`;
  return 'team page: none (nothing stored, no team file)';
}

// tasks team show | tasks team set --file PATH [--revision N]: the team page (TT-107). set
// without --revision reads the page's revision right before the write: it stops a save
// racing this one, not an edit another admin made since you read it.
async function cmdTeam(ctx) {
  const [action] = ctx.args;
  const v = ctx.values;
  const files = v.file ?? [];
  if (action === 'show') {
    if (files.length || v.revision !== undefined) throw new UsageError('team show takes no --file or --revision');
    const data = await request(ctx.config(), 'GET', '/api/team');
    if (ctx.json) return printJson(data);
    const page = isObject(data.team) ? data.team : {};
    const head = page.hidden_head ? '\n(its title and intro, above the first "## ", only the website shows)' : '';
    return out(page.text ? `${teamLine(page)}${head}\n\n${page.text}` : `${teamLine(page)}${head}`);
  }
  if (action !== 'set') throw new UsageError(`team takes show or set, got "${action}"`);
  if (files.length !== 1) throw new UsageError('team set takes one --file PATH (a UTF-8 markdown file; "-" = stdin)');
  const text = readText(undefined, files[0], 'TEXT', '--file');
  let revision;
  if (v.revision !== undefined) {
    if (!/^[0-9]{1,9}$/.test(v.revision)) throw new UsageError(`--revision is a whole number, got "${v.revision}"`);
    revision = Number(v.revision);
  }
  const cfg = ctx.config();
  if (revision === undefined) {
    const now = await request(cfg, 'GET', '/api/team');
    revision = isObject(now.team) && Number.isInteger(now.team.revision) ? now.team.revision : 0;
  }
  const data = await request(cfg, 'PUT', '/api/team', { body: { text, revision } });
  if (ctx.json) return printJson(data);
  const page = isObject(data.team) ? data.team : {};
  out(`${teamLine(page)}\nthe next kit and get_contract carry it; a kit already handed out keeps the old text`);
}

export {
  cmdAllow,
  cmdApprove,
  cmdBoard,
  cmdPeople,
  cmdRemove,
  cmdRole,
  cmdTeam,
};
