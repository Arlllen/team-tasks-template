#!/usr/bin/env node
// The team-tasks kit bootstrap (TT-62), handed out by the tracker at
// GET /agent-kit/bootstrap.mjs (no key needed: it holds no secret). It refreshes the
// agent kit in the folder it sits in without the kit's own CLI: a kit from before
// versions (it has no `upgrade`), or one whose CLI does not start. From the kit folder:
//
//   curl -sSO <the tracker>/agent-kit/bootstrap.mjs && node bootstrap.mjs
//   PowerShell: iwr <the tracker>/agent-kit/bootstrap.mjs -OutFile bootstrap.mjs; node bootstrap.mjs
//
// The same work as `tasks upgrade`: a kit with a key (in its tasks.config.json, else its
// .mcp.json) keeps that key and its own url; a kit without one takes the key where the
// CLI looks (env TASKS_TOKEN, tasks.config.json in the current folder,
// ~/.team-tasks.json), and the url too when its own files name none. It asks
// GET /api/agent-kit/files with that key, writes every file (lib/ too) into a temp
// folder inside the kit and then over the old ones (tasks.config.json last), puts the
// url and the key into both configs with the new ?kit=N address, keeps every other
// server of .mcp.json, and prints the two `claude mcp` lines that register the tools
// again. The key goes only to the url found there, never anywhere else.
// Node 18 or newer, built-ins only. Exit codes: 0 done; 1 the server refused or could
// not be reached (nothing written); 2 not a kit folder, or no url or no key.

import { existsSync, mkdirSync, mkdtempSync, readFileSync, renameSync, rmSync, writeFileSync } from 'node:fs';
import { homedir } from 'node:os';
import { dirname, join, resolve, sep } from 'node:path';
import { fileURLToPath } from 'node:url';

const KIT_DIR = dirname(fileURLToPath(import.meta.url));
const CONFIG = 'tasks.config.json';
const MCP = '.mcp.json';
const SERVER = 'team-tasks';
const HOME_FILE = '.team-tasks.json';
// A file name the server may send: one folder level at most (lib/), plain characters.
const SAFE_NAME = /^(?:[A-Za-z0-9_][A-Za-z0-9_.-]*\/)?[A-Za-z0-9_.][A-Za-z0-9_.-]*$/;
const REQUIRED = ['tasks.mjs', CONFIG, MCP];
// The prefix `tasks upgrade` uses too, so either one sweeps what a killed run left.
const TEMP_PREFIX = '.tasks-upgrade-';
const TIMEOUT_MS = 30000;
const CLAUDE = '"${CLAUDE_CODE_EXECPATH:-claude}"';

class Stop extends Error {
  constructor(exit, message) {
    super(message);
    this.exit = exit;
  }
}

function isObject(value) {
  return value !== null && typeof value === 'object' && !Array.isArray(value);
}

// A JSON object from a file, or null (missing, unreadable or broken: this script is
// the repair, so a broken file is one place fewer to look, not a stop).
function readJson(path) {
  try {
    const value = JSON.parse(readFileSync(path, 'utf8').replace(/^\uFEFF/, ''));
    return isObject(value) ? value : null;
  } catch {
    return null;
  }
}

function text(value) {
  return typeof value === 'string' && value.trim() !== '' ? value.trim() : null;
}

function jsonText(value) {
  return `${JSON.stringify(value, null, 2)}\n`;
}

function serverOf(mcp) {
  const servers = isObject(mcp) && isObject(mcp.mcpServers) ? mcp.mcpServers : null;
  return servers && isObject(servers[SERVER]) ? servers[SERVER] : null;
}

// What a .mcp.json gives: the tracker's address (the MCP url without /mcp?kit=N) and
// the key of its bearer header.
function fromMcp(mcp) {
  const server = serverOf(mcp);
  if (!server) return { url: null, token: null };
  const header = isObject(server.headers) ? text(server.headers.Authorization) : null;
  const bearer = header ? /^Bearer\s+(\S+)$/i.exec(header) : null;
  let url = null;
  try {
    const parsed = new URL(server.url);
    url = `${parsed.origin}${parsed.pathname.replace(/\/mcp\/?$/, '')}`;
  } catch {
    // no address there
  }
  return { url, token: bearer ? bearer[1] : null };
}

function fromConfig(config) {
  return { url: text(config?.url), token: text(config?.token) };
}

function samePath(a, b) {
  const x = resolve(a);
  const y = resolve(b);
  return process.platform === 'win32' ? x.toLowerCase() === y.toLowerCase() : x === y;
}

// The kit's own places first, then the others in the CLI's order. A kit with a key keeps
// its own key and its own url (review T1: the env governs a shell's commands, never a
// keyed kit's files); a kit without one takes the key from the others, and the url too
// when its own files name none.
function findUrlAndKey() {
  const own = [
    { ...fromConfig(readJson(join(KIT_DIR, CONFIG))), name: `${CONFIG} next to it` },
    { ...fromMcp(readJson(join(KIT_DIR, MCP))), name: `${MCP} next to it` },
  ];
  const others = [{ url: text(process.env.TASKS_URL), token: text(process.env.TASKS_TOKEN), name: 'env' }];
  if (!samePath(process.cwd(), KIT_DIR)) {
    others.push({ ...fromConfig(readJson(join(process.cwd(), CONFIG))), name: `${CONFIG} in the current folder` });
  }
  const home = join(homedir(), HOME_FILE);
  others.push({ ...fromConfig(readJson(home)), name: `file ${home}` });
  const url = [...own, ...others].find((place) => place.url);
  const ownToken = own.find((place) => place.token);
  const token = ownToken ?? others.find((place) => place.token);
  if (!url) {
    throw new Stop(2, "no url: the kit's tasks.config.json and .mcp.json name none; set TASKS_URL to the tracker's address");
  }
  if (!token) {
    throw new Stop(
      2,
      'no key: this kit carries none (a kit fetched with an API token); put that token in TASKS_TOKEN or ' +
        `~/${HOME_FILE} and run this again: the key then goes into the kit`,
    );
  }
  // What the output's first line says about the key that goes into the files.
  let from = `the key from ${token.name === 'env' ? 'env TASKS_TOKEN' : token.name}, now in the kit`;
  if (ownToken) from = token === own[0] ? "the kit's own key kept" : `the kit's own key kept, from ${token.name}`;
  return {
    url: normaliseUrl(url.url, url.name === 'env' ? 'env TASKS_URL' : url.name),
    token: token.token,
    from,
  };
}

function normaliseUrl(raw, source) {
  let parsed = null;
  try {
    parsed = new URL(raw);
  } catch {
    // below
  }
  if (!parsed || (parsed.protocol !== 'http:' && parsed.protocol !== 'https:')) {
    throw new Stop(2, `invalid url "${raw}" (from ${source}): expected http(s)://host[:port]`);
  }
  return `${parsed.origin}${parsed.pathname}`.replace(/\/+$/, '');
}

function snippet(value) {
  const flat = String(value ?? '').replace(/\s+/g, ' ').trim();
  return flat.length > 200 ? `${flat.slice(0, 200)}...` : flat;
}

async function fetchFiles(url, token) {
  const target = `${url}/api/agent-kit/files?with_key=1`;
  let res;
  let body;
  try {
    res = await fetch(target, {
      headers: { Authorization: `Bearer ${token}`, Accept: 'application/json' },
      redirect: 'manual',
      signal: AbortSignal.timeout(TIMEOUT_MS),
    });
    body = await res.text();
  } catch (err) {
    const cause = err && err.cause ? err.cause.message || err.cause.code : err && err.message;
    throw new Stop(1, `cannot reach ${target}: ${cause}; nothing was written`);
  }
  if (res.status !== 200) {
    let said = snippet(body);
    try {
      const error = JSON.parse(body).error;
      if (isObject(error)) said = `${error.code}: ${error.message}`;
    } catch {
      // not the API's error shape
    }
    throw new Stop(1, `GET ${target} answered ${res.status} (${said}); nothing was written`);
  }
  try {
    return JSON.parse(body);
  } catch {
    throw new Stop(1, `GET ${target}: not JSON (${snippet(body)}); nothing was written`);
  }
}

// {kit: N, files: {name: text}} with safe names, the three a kit needs, the configs.
function checkFiles(data) {
  const bad = (why) => new Stop(1, `GET /api/agent-kit/files: ${why}; nothing was written`);
  if (!isObject(data) || !Number.isSafeInteger(data.kit) || data.kit < 0 || !isObject(data.files)) {
    throw bad('expected {"kit": N, "files": {name: text}}');
  }
  for (const [name, content] of Object.entries(data.files)) {
    if (!SAFE_NAME.test(name) || name.split('/').some((part) => part === '.' || part === '..')) {
      throw bad(`a file name a kit cannot hold, "${name}"`);
    }
    if (typeof content !== 'string') throw bad(`"${name}" is not text`);
  }
  for (const name of REQUIRED) {
    if (!Object.hasOwn(data.files, name)) throw bad(`no ${name}`);
  }
  let config = null;
  let mcp = null;
  try {
    config = JSON.parse(data.files[CONFIG]);
    mcp = JSON.parse(data.files[MCP]);
  } catch {
    // below
  }
  const server = serverOf(mcp);
  if (!isObject(config) || !server || typeof server.url !== 'string') throw bad(`${CONFIG} or ${MCP} is not the kit's`);
  return { kit: data.kit, files: data.files, config, mcp, server };
}

// The file modes of the zip: the configs hold the key.
function modeOf(name) {
  if (name === CONFIG || name === MCP) return 0o600;
  return name.endsWith('.mjs') ? 0o755 : 0o644;
}

// Every file into a temp folder inside the kit first, then one by one over the old
// ones, tasks.config.json (the version) last; the temp folder goes in any case.
function writeKit(files) {
  const names = [...Object.keys(files).filter((name) => name !== CONFIG), CONFIG];
  let temp;
  try {
    temp = mkdtempSync(join(KIT_DIR, TEMP_PREFIX));
  } catch (err) {
    throw new Stop(1, `cannot write into ${KIT_DIR}: ${err.message}; nothing was written`);
  }
  try {
    try {
      for (const name of names) {
        const path = join(temp, name);
        mkdirSync(dirname(path), { recursive: true });
        writeFileSync(path, files[name], { encoding: 'utf8', mode: modeOf(name) });
      }
    } catch (err) {
      throw new Stop(1, `could not write the new kit, nothing changed: ${err.message}`);
    }
    let moved = 0;
    try {
      for (const name of names) {
        const path = join(KIT_DIR, name);
        mkdirSync(dirname(path), { recursive: true });
        renameSync(join(temp, name), path);
        moved += 1;
      }
    } catch (err) {
      throw new Stop(1, `stopped after ${moved} of ${names.length} files (${err.message}); run it again`);
    }
    return names;
  } finally {
    rmSync(temp, { recursive: true, force: true });
  }
}

// A path as bash and PowerShell take it: forward slashes, single quotes when needed.
function shellPath(path) {
  const forward = path.split(sep).join('/');
  return /[^A-Za-z0-9_./:~+-]/.test(forward) ? `'${forward}'` : forward;
}

async function main() {
  if (!existsSync(join(KIT_DIR, 'tasks.mjs')) && !existsSync(join(KIT_DIR, CONFIG))) {
    throw new Stop(
      2,
      `${KIT_DIR} is not a kit folder (no tasks.mjs, no ${CONFIG}): put bootstrap.mjs into the kit folder and run it there`,
    );
  }
  const found = findUrlAndKey();
  const local = readJson(join(KIT_DIR, CONFIG));
  const before = local && Number.isSafeInteger(local.kit) && local.kit >= 0 ? local.kit : null;
  const served = checkFiles(await fetchFiles(found.url, found.token));
  // The server's MCP address moved onto the url found (its path and ?kit=N), the key
  // in its header; the kit's own .mcp.json keeps its other servers.
  let mcpUrl = served.server.url;
  try {
    const parsed = new URL(served.server.url);
    mcpUrl = `${found.url}${parsed.pathname}${parsed.search}`;
  } catch {
    // the server's as it is
  }
  const server = { ...served.server, url: mcpUrl, headers: { Authorization: `Bearer ${found.token}` } };
  const files = { ...served.files, [CONFIG]: jsonText({ ...served.config, url: found.url, token: found.token }) };
  const localMcp = readJson(join(KIT_DIR, MCP));
  const base = localMcp && isObject(localMcp.mcpServers) ? localMcp : served.mcp;
  files[MCP] = jsonText({ ...base, mcpServers: { ...base.mcpServers, [SERVER]: server } });
  const written = writeKit(files);
  const key = `$(grep -o 'Bearer [^"]*' ${shellPath(join(KIT_DIR, MCP))})`;
  process.stdout.write(
    [
      `kit upgraded ${before ?? 'none'} -> ${served.kit} by the bootstrap (${written.length} files in ${shellPath(KIT_DIR)}, ${found.from})`,
      'if the team-tasks server is registered, register it again with the new address, one line at a time, ' +
        'not chained with && (the first may answer that there is none at user scope: run the second anyway):',
      `${CLAUDE} mcp remove ${SERVER} -s user`,
      `${CLAUDE} mcp add --transport http ${SERVER} "${mcpUrl}" --header "Authorization: ${key}" --scope user`,
      `the tracker kit is now version ${served.kit}`,
      '',
    ].join('\n'),
  );
}

main().then(
  () => {
    process.exitCode = 0;
  },
  (err) => {
    if (err instanceof Stop) {
      process.stderr.write(`error: ${err.message}\n`);
      process.exitCode = err.exit;
    } else {
      process.stderr.write(`error: internal: ${(err && err.stack) || err}\n`);
      process.exitCode = 1;
    }
  },
);
