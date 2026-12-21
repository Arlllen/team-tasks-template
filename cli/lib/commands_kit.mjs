// tasks CLI: the kit's version and `upgrade` (TT-58). A kit is the folder this CLI
// came in: tasks.mjs, lib/, CLAUDE.md, README.md, tasks.config.json (the url, the
// key, "kit": N) and .mcp.json (the MCP address with ?kit=N and the key). The server
// says the version it hands out today in every answer (X-Team-Tasks-Kit); when that
// is newer, `upgrade` fetches the current files and puts them over the old ones.
// TT-62 (owner, 2026-09-25: after the first kit, every update is the agent's own): a
// kit with a key upgrades with its own key and url (review T1); a kit without one takes
// the key from wherever the CLI looks and writes it into both configs, so it upgrades
// itself where the key is set. The kit folder is the one it sits in. When the CLI
// itself is broken, the server's bootstrap (agent-kit/bootstrap.mjs, GET
// /agent-kit/bootstrap.mjs) does the same work.

import {
  existsSync, mkdirSync, mkdtempSync, readdirSync, readFileSync, renameSync, rmSync, statSync, writeFileSync,
} from 'node:fs';
import { dirname, join } from 'node:path';

import { quietKitNotice, request, snippet } from './api.mjs';
import { bootstrapLine, clean, CLI_DIR, KIT_CONFIG, nonEmpty, normaliseUrl, readKit, shellPath } from './config.mjs';
import { ApiError, UsageError } from './errors.mjs';
import { out, printJson } from './format.mjs';

const MCP_CONFIG = '.mcp.json';
const MCP_SERVER = 'team-tasks';
// A kit file's name as the server may send it: one folder level at most (lib/),
// plain characters, never "." or ".." as a part.
const SAFE_NAME = /^(?:[A-Za-z0-9_][A-Za-z0-9_.-]*\/)?[A-Za-z0-9_.][A-Za-z0-9_.-]*$/;
// The files a kit cannot be without; tasks.config.json moves last (below).
const REQUIRED = ['tasks.mjs', KIT_CONFIG, MCP_CONFIG];
// The temp folders of writeKit; one older than this is a run that was killed (review
// S4), a younger one may be another run's at work.
const TEMP_PREFIX = '.tasks-upgrade-';
const TEMP_STALE_MS = 10 * 60 * 1000;

// The file modes of the zip (app/bot/kit.py): the configs hold the key.
function modeOf(name) {
  if (name === KIT_CONFIG || name === MCP_CONFIG) return 0o600;
  return name.endsWith('.mjs') ? 0o755 : 0o644;
}

function readJsonText(text) {
  try {
    return JSON.parse(text.replace(/^\uFEFF/, ''));
  } catch {
    return null;
  }
}

function readJson(path) {
  try {
    return readJsonText(readFileSync(path, 'utf8'));
  } catch {
    return null;
  }
}

function isObject(value) {
  return value !== null && typeof value === 'object' && !Array.isArray(value);
}

function jsonText(value) {
  return `${JSON.stringify(value, null, 2)}\n`;
}

// The Authorization header of the `team-tasks` server in a .mcp.json, or null.
function mcpHeader(mcp) {
  const server = isObject(mcp) && isObject(mcp.mcpServers) ? mcp.mcpServers[MCP_SERVER] : null;
  const header = isObject(server) && isObject(server.headers) ? server.headers.Authorization : null;
  return typeof header === 'string' && header !== '' ? header : null;
}

// The answer of GET /api/agent-kit/files: {kit: N, files: {name: text}} with safe
// names, the three a kit needs among them, and the two configs as JSON objects.
function checkFiles(data) {
  const bad = (why) => new ApiError('bad_response', `GET /api/agent-kit/files: ${why}: ${snippet(JSON.stringify(data))}`);
  if (!isObject(data) || !Number.isSafeInteger(data.kit) || data.kit < 0 || !isObject(data.files)) {
    throw bad('expected {"kit": N, "files": {name: text}}');
  }
  for (const [name, text] of Object.entries(data.files)) {
    const parts = name.split('/');
    if (!SAFE_NAME.test(name) || parts.some((part) => part === '.' || part === '..')) {
      throw bad(`a file name a kit cannot hold, "${name}"`);
    }
    if (typeof text !== 'string') throw bad(`"${name}" is not text`);
  }
  for (const name of REQUIRED) {
    if (!Object.hasOwn(data.files, name)) throw bad(`no ${name}`);
  }
  const config = readJsonText(data.files[KIT_CONFIG]);
  const mcp = readJsonText(data.files[MCP_CONFIG]);
  const server = isObject(mcp) && isObject(mcp.mcpServers) ? mcp.mcpServers[MCP_SERVER] : null;
  if (!isObject(config) || !isObject(server) || typeof server.url !== 'string') {
    throw bad(`${KIT_CONFIG} or ${MCP_CONFIG} is not the kit's`);
  }
  return { kit: data.kit, files: data.files, config, mcp, server };
}

// The two lines that register the tools again, at user scope, the one the kit's
// CLAUDE.md registers with, in the words of its step 1 (TT-53): Claude Code's own
// program from CLAUDE_CODE_EXECPATH (`claude` where the variable is not set), and the
// key read from this kit's .mcp.json inside the command, so no line carries it. The
// remove names that scope (TT-58 review MF2): run in the kit folder, where the stale
// notice sends the agent, the kit's own .mcp.json is a project-scope `team-tasks` too,
// and a remove without `-s` refuses ("exists in multiple scopes"); the project entry
// needs nothing, upgrade has just rewritten that .mcp.json with the new ?kit=.
const CLAUDE = '"${CLAUDE_CODE_EXECPATH:-claude}"';

function reregisterLines(url) {
  const key = `$(grep -o 'Bearer [^"]*' ${shellPath(join(CLI_DIR, MCP_CONFIG))})`;
  return [
    `${CLAUDE} mcp remove ${MCP_SERVER} -s user`,
    `${CLAUDE} mcp add --transport http ${MCP_SERVER} "${url}" --header "Authorization: ${key}" --scope user`,
  ];
}

// How to run them (TT-53, review R2): the remove exits 1 when nothing is registered at
// user scope, so the two lines chained with && would skip the add.
const ONE_BY_ONE =
  'one line at a time, not chained with && (the first may answer that there is none at user scope: run the second anyway)';

// The temp folders a killed run left in the kit folder (review S4): only folders named
// .tasks-upgrade-*, only in the kit folder, only those untouched for TEMP_STALE_MS.
// A failure to remove one is no reason to stop.
function sweepTemps(now = Date.now()) {
  let entries;
  try {
    entries = readdirSync(CLI_DIR, { withFileTypes: true });
  } catch {
    return;
  }
  for (const entry of entries) {
    if (!entry.isDirectory() || !entry.name.startsWith(TEMP_PREFIX)) continue;
    const path = join(CLI_DIR, entry.name);
    try {
      if (now - statSync(path).mtimeMs > TEMP_STALE_MS) rmSync(path, { recursive: true, force: true });
    } catch {
      // gone already, or not ours to remove
    }
  }
}

// Every file into a temp folder inside the kit first; only when all of them are
// there, one by one over the old ones, tasks.config.json (the version) last: a
// half-written kit is worse than a stale one, and a stop halfway still says the old
// version, so `upgrade` runs again. The temp folder goes in any case.
function writeKit(files) {
  const names = [...Object.keys(files).filter((name) => name !== KIT_CONFIG), KIT_CONFIG];
  const nothingChanged = (err) => new ApiError('upgrade_failed', `could not write the new kit, nothing changed: ${err.message}`);
  sweepTemps();
  let temp;
  try {
    temp = mkdtempSync(join(CLI_DIR, TEMP_PREFIX));
  } catch (err) {
    throw nothingChanged(err); // a kit folder the CLI cannot write to
  }
  try {
    try {
      for (const name of names) {
        const path = join(temp, name);
        mkdirSync(dirname(path), { recursive: true });
        writeFileSync(path, files[name], { encoding: 'utf8', mode: modeOf(name) });
      }
    } catch (err) {
      throw nothingChanged(err);
    }
    const moved = [];
    try {
      for (const name of names) {
        const path = join(CLI_DIR, name);
        mkdirSync(dirname(path), { recursive: true });
        renameSync(join(temp, name), path);
        moved.push(name);
      }
    } catch (err) {
      throw new ApiError(
        'upgrade_failed',
        `the upgrade stopped after ${moved.length} of ${names.length} files (${err.message}); ` +
          'the kit still says its old version: run "tasks upgrade" again',
      );
    }
    return names;
  } finally {
    rmSync(temp, { recursive: true, force: true });
  }
}

// The server's MCP address moved onto the url this run asked: its path and ?kit=M.
function ownMcpUrl(ownUrl, served) {
  try {
    const parsed = new URL(served);
    return `${ownUrl}${parsed.pathname}${parsed.search}`;
  } catch {
    return served;
  }
}

// How the kit's own file is named in an invalid-url error.
const OWN_FILE = `${KIT_CONFIG} next to the CLI`;

async function cmdUpgrade(ctx) {
  quietKitNotice(); // this command says it itself
  const kit = readKit();
  if (!kit.found) {
    if (existsSync(kit.path)) {
      throw new UsageError(
        `cannot read ${kit.path}: the server's bootstrap rewrites a kit whose files are broken, ` +
          `with the key and the address of its .mcp.json: ${bootstrapLine(null)}`,
      );
    }
    throw new UsageError(
      `upgrade refreshes a kit folder, and there is no ${KIT_CONFIG} next to the CLI (${CLI_DIR}): ` +
        "get a kit from the website's gear -> Agent kit or /agents in the bot",
    );
  }
  // TT-62 review T1 (orchestrator): a kit with a key keeps its own key and its own url,
  // in the files and for the request (so the texts are rendered for its own owner, by
  // its own server): TASKS_URL / TASKS_TOKEN govern the run's other commands, never a
  // keyed kit's files (the TT-58 review S2 case: a shell set up for a local server and a
  // production kit). Only a kit without a key takes the key from wherever the CLI looks
  // (and the url too when its config names none) and writes them in; with no key
  // anywhere, the hint says where to put one.
  const local = readJson(kit.path);
  const ownToken = isObject(local) ? clean(local.token) : null;
  const ownUrl = isObject(local) && nonEmpty(clean(local.url)) ? normaliseUrl(clean(local.url), OWN_FILE) : null;
  let cfg;
  let from;
  if (nonEmpty(ownToken)) {
    cfg = { url: ownUrl ?? ctx.config().url, token: ownToken };
    from = "the kit's own key kept";
  } else {
    const run = ctx.config();
    cfg = { url: ownUrl ?? run.url, token: run.token };
    from = `the key from ${run.tokenSource}, now in the kit`;
  }
  const mcpPath = join(CLI_DIR, MCP_CONFIG);
  const localMcp = existsSync(mcpPath) ? readJson(mcpPath) : null;
  const header = `Bearer ${cfg.token}`;
  const query = new URLSearchParams({ with_key: '1' });
  const answer = checkFiles(await request(cfg, 'GET', '/api/agent-kit/files', { query }));
  const before = kit.version;
  const after = answer.kit;
  const server = { ...answer.server, url: ownMcpUrl(cfg.url, answer.server.url), headers: { Authorization: header } };
  const reregister = reregisterLines(server.url);
  const current = before !== null && before >= after;
  // Both configs already carry the key: a current kit has nothing to write.
  const keyed = isObject(local) && clean(local.token) === cfg.token && mcpHeader(localMcp) === header;
  if (current && keyed) {
    if (ctx.json) return printJson({ kit_before: before, kit_after: before, files_written: [], reregister });
    const again = `if the team-tasks tools still say the kit is out of date, register them again, ${ONE_BY_ONE}:`;
    return out([`kit ${before} is current (${from})`, again, ...reregister].join('\n'));
  }
  // The server's config for this key's owner, on the kit's url, with the key above;
  // the .mcp.json keeps every other server a person added (review S3), only
  // `team-tasks` is replaced (in its place).
  const files = { ...answer.files, [KIT_CONFIG]: jsonText({ ...answer.config, url: cfg.url, token: cfg.token }) };
  const base = isObject(localMcp) && isObject(localMcp.mcpServers) ? localMcp : answer.mcp;
  files[MCP_CONFIG] = jsonText({ ...base, mcpServers: { ...base.mcpServers, [MCP_SERVER]: server } });
  const written = writeKit(files);
  if (ctx.json) return printJson({ kit_before: before, kit_after: after, files_written: written, reregister });
  // The first line always says which key went into the files and where it came from.
  const head = current ? `kit ${before} is current, written again (${from})` : `kit upgraded ${before ?? 'none'} -> ${after} (${from})`;
  return out(
    [
      head,
      `if the team-tasks server is registered, register it again with the new address, ${ONE_BY_ONE}:`,
      ...reregister,
      `the tracker kit is now version ${after}`,
    ].join('\n'),
  );
}

export {
  cmdUpgrade,
};
