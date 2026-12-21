// tasks CLI: find and links (TT-21): past texts, links and file names across every task,
// with their context (GET /api/search), and one task's links (GET /api/tasks/{id}/links).

import { expectObject, listFrom, request, SHAPES } from './api.mjs';
import { parseId, parseWho, readLine, resolveAuthor } from './args.mjs';
import { taskLink } from './commands_write.mjs';
import { kyivDay, parseDay } from './dates.mjs';
import { UsageError } from './errors.mjs';
import { out, printJson } from './format.mjs';

// The kinds of hit find asks for (the server's `kind`); none of them: every kind.
const KIND_FLAGS = ['links', 'files', 'text'];
// The server's page: 1 to 200 hits (50 when --limit is left out).
const LIMIT_MAX = 200;

function parseLimit(raw) {
  const value = String(raw).trim();
  if (!/^[1-9][0-9]*$/.test(value) || Number(value) > LIMIT_MAX) {
    throw new UsageError(`--limit takes a whole number from 1 to ${LIMIT_MAX}, got "${raw}"`);
  }
  return Number(value);
}

// --by WHO: `@username`, a user id and `me` go to the server as they are (it knows the
// teammates who left too); a name is looked up here, among them as well.
async function byParam(ctx, who) {
  if (typeof who === 'number') return String(who);
  if (who.startsWith('@') || who.toLowerCase() === 'me') return who;
  return String(await resolveAuthor(ctx, who));
}

function personName(person) {
  if (!person || typeof person !== 'object') return '?';
  return typeof person.name === 'string' && person.name ? person.name : `#${person.id}`;
}

// A link hit's own link, a file hit's file name (the review's MUST-FIX 1: two links of one
// comment are two hits, each names its own); nothing for the other hits. TT-20a: a file
// attached to the task carries its id ("#31 shot.png": tasks download 31 saves it); a
// Monday file name has none.
function ownValue(hit) {
  if (hit.where === 'link' && typeof hit.link === 'string') return hit.link;
  if (hit.where === 'file' && hit.file && typeof hit.file === 'object') {
    return Number.isInteger(hit.file.id) ? `#${hit.file.id} ${hit.file.filename}` : hit.file.filename;
  }
  return null;
}

// What a hit is, as its line says it: the server's `where`, but a `description` hit is the
// task's own text, its title and description (a title hit is no description).
const HIT_KINDS = { description: 'task text' };

// "#12 [Sales] Title (Working on it) - comment by Ann Kovalenko, 12.06.2026": the task,
// then what the hit is, who wrote it and the day (in Kyiv, as --since / --until count); a
// link or file hit ends with its own value: "- link by ..., 12.06.2026: https://...".
function hitHead(hit) {
  const task = hit.task;
  const board = typeof task.board_name === 'string' ? task.board_name : task.board;
  const who = `${personName(hit.author)}, ${kyivDay(hit.at)}`;
  const kind = Object.hasOwn(HIT_KINDS, hit.where) ? HIT_KINDS[hit.where] : hit.where;
  const what = hit.where === 'people' ? `its people (the task by ${who})` : `${kind} by ${who}`;
  const own = ownValue(hit);
  return `#${task.id} [${board}] ${task.title} (${task.status}) - ${what}${own === null ? '' : `: ${own}`}`;
}

// The task line, the task's link (URL/?task=ID, as add and update print it: the hit opens
// from it), then the words around the match and the links of that text.
function hitLines(hit, cfg) {
  const lines = [hitHead(hit), taskLink(cfg, hit.task.id)];
  if (typeof hit.snippet === 'string' && hit.snippet) lines.push(`    ${hit.snippet}`);
  for (const link of hit.links) lines.push(`    ${link}`);
  return lines;
}

// tasks find [WORDS... | --q-file PATH] [--links | --files | --text] [--board SLUG] [--by
// WHO] [--since DATE] [--until DATE] [--open] [--limit N]. Every usage error exits 2 before
// a request.
async function cmdFind(ctx) {
  const v = ctx.values;
  const kinds = KIND_FLAGS.filter((flag) => v[flag]);
  if (kinds.length > 1) {
    throw new UsageError(`use one of --links, --files or --text, not ${kinds.map((k) => `--${k}`).join(' and ')}`);
  }
  if (v.board !== undefined && v.board.trim() === '') throw new UsageError('--board needs a board slug - run "tasks boards"');
  const since = v.since === undefined ? null : parseDay(v.since, '--since');
  const until = v.until === undefined ? null : parseDay(v.until, '--until');
  if (since !== null && until !== null && until < since) throw new UsageError(`--until ${v.until} is before --since ${v.since}`);
  const limit = v.limit === undefined ? null : parseLimit(v.limit);
  const by = v.by === undefined ? null : parseWho(v.by, '--by');
  const typed = ctx.args.join(' ').trim();
  const words = readLine(typed === '' ? undefined : typed, v['q-file'], 'WORDS', '--q-file') ?? '';
  const query = new URLSearchParams();
  if (words) query.set('q', words);
  if (kinds.length) query.set('kind', kinds[0]);
  if (v.board !== undefined) query.set('board', v.board.trim());
  if (by !== null) query.set('by', await byParam(ctx, by));
  if (since !== null) query.set('since', since);
  if (until !== null) query.set('until', until);
  if (v.open) query.set('include_done', '0');
  if (limit !== null) query.set('limit', String(limit));
  const cfg = ctx.config();
  const data = await request(cfg, 'GET', '/api/search', { query });
  const hits = listFrom(data, 'hits', SHAPES.hit);
  for (const hit of hits) expectObject(hit.task, SHAPES.task, 'a hit of GET /api/search');
  if (ctx.json) return printJson(data);
  if (hits.length === 0) return out('no hits');
  const blocks = hits.map((hit) => hitLines(hit, cfg).join('\n'));
  const total = Number.isInteger(data.total) ? data.total : hits.length;
  const more = total - hits.length;
  if (more > 0) {
    const room = Math.min(total, LIMIT_MAX);
    blocks.push(room > hits.length ? `${more} more: --limit ${room}` : `${more} more: narrow it with --since, --until, --by or --board`);
  }
  out(blocks.join('\n\n'));
}

// "https://... (comment #88 by Ann Kovalenko, 12.06.2026)"; a file: "file: brief.pdf (...)".
function linkLine(link) {
  const where = link.where === 'comment' ? `comment #${link.comment_id}` : 'description';
  const value = link.kind === 'file' ? `file: ${link.filename}` : link.url;
  return `${value} (${where} by ${personName(link.author)}, ${kyivDay(link.found_at)})`;
}

// tasks links ID: one line per link or file name of the task's description and comments.
async function cmdLinks(ctx) {
  const id = parseId(ctx.args[0]);
  const path = `/api/tasks/${id}/links`;
  const data = await request(ctx.config(), 'GET', path);
  const links = listFrom(data, 'links', SHAPES.link);
  if (ctx.json) return printJson(data);
  if (links.length === 0) return out('no links');
  out(links.map(linkLine).join('\n'));
}

export {
  cmdFind,
  cmdLinks,
};
