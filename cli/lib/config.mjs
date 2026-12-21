// tasks CLI: where the url and the token come from (flags, env, the config files).

import { existsSync, readFileSync } from 'node:fs';
import { homedir } from 'node:os';
import { dirname, join, resolve, sep } from 'node:path';
import { fileURLToPath } from 'node:url';

import { UsageError } from './errors.mjs';

// The agent kit's config (TT-41): the zip puts it next to tasks.mjs with the
// url and the person's token, so the CLI works with nothing set. Also looked
// for in the current folder. The older home file comes last.
const KIT_CONFIG = 'tasks.config.json';
// The entry's folder (tasks.mjs): this module sits in lib/ next to it.
const CLI_DIR = dirname(dirname(fileURLToPath(import.meta.url)));
const CONFIG_BASENAME = '.team-tasks.json';

// ------------------------------------------------------------------- config

function nonEmpty(value) {
  return typeof value === 'string' && value !== '';
}

// TT-53 (from TT-22): a url or a token loses the whitespace around it. An env file
// saved on Windows gives TASKS_TOKEN=abc\r (the README's `/token` recipe), a config
// edited by hand a padded token: both answered 401 with no hint. A value of
// whitespace alone counts as missing, so the next place is asked.
function clean(value) {
  return typeof value === 'string' ? value.trim() : value;
}

function readConfigFile(path) {
  if (!existsSync(path)) return { found: false, data: {} };
  let data;
  try {
    data = JSON.parse(readFileSync(path, 'utf8').replace(/^\uFEFF/, ''));
  } catch (err) {
    throw new UsageError(`cannot read ${path}: ${err.message}`);
  }
  if (!data || typeof data !== 'object' || Array.isArray(data)) {
    throw new UsageError(`${path} must hold a JSON object like {"url": "...", "token": "..."}`);
  }
  for (const key of ['url', 'token']) {
    if (data[key] !== undefined && data[key] !== null && typeof data[key] !== 'string') {
      throw new UsageError(`${path}: "${key}" must be a string`);
    }
  }
  return { found: true, data };
}

function samePath(a, b) {
  const x = resolve(a);
  const y = resolve(b);
  return process.platform === 'win32' ? x.toLowerCase() === y.toLowerCase() : x === y;
}

// The config files in lookup order, each once: the kit's file next to the CLI,
// the one in the current folder (skipped when that is the CLI's own folder),
// the home file. `source` is how `me` and `config` name where a value came from.
function configFiles() {
  const files = [{ path: join(CLI_DIR, KIT_CONFIG), source: `${KIT_CONFIG} next to the CLI`, kit: true }];
  if (!samePath(process.cwd(), CLI_DIR)) {
    files.push({ path: join(process.cwd(), KIT_CONFIG), source: `${KIT_CONFIG} in the current folder` });
  }
  const home = join(homedir(), CONFIG_BASENAME);
  files.push({ path: home, source: `file ${home}`, home: true });
  return files.map((file) => ({ ...file, found: null, token: false }));
}

// Precedence per value: flag, then env, then the config files in order. A file
// is read only while a value is still missing (or when `config` reports on
// them). A file with "token": null (a kit fetched with a bearer) gives its url
// only; the token then comes from a later place.
function resolveConfig(values, env, { alwaysReadFile = false } = {}) {
  const files = configFiles();
  const fromArgs = (flag, envName) => {
    const given = clean(values[flag]);
    if (nonEmpty(given)) return { value: given, source: `flag --${flag}` };
    const set = clean(env[envName]);
    if (nonEmpty(set)) return { value: set, source: `env ${envName}` };
    return null;
  };
  let url = fromArgs('url', 'TASKS_URL');
  let token = fromArgs('token', 'TASKS_TOKEN');
  for (const file of files) {
    if (url && token && !alwaysReadFile) break;
    const { found, data } = readConfigFile(file.path);
    const fileUrl = clean(data.url);
    const fileToken = clean(data.token);
    file.found = found;
    file.token = nonEmpty(fileToken);
    if (!url && nonEmpty(fileUrl)) url = { value: fileUrl, source: file.source };
    if (!token && nonEmpty(fileToken)) token = { value: fileToken, source: file.source };
  }
  url ??= { value: null, source: null };
  token ??= { value: null, source: null };
  if (url.value !== null) url.value = normaliseUrl(url.value, url.source);
  const home = files.find((file) => file.home);
  return { url, token, files, file: home.path, fileFound: home.found };
}

function normaliseUrl(raw, source) {
  let parsed;
  try {
    parsed = new URL(raw);
  } catch {
    parsed = null;
  }
  if (!parsed || (parsed.protocol !== 'http:' && parsed.protocol !== 'https:')) {
    throw new UsageError(`invalid url "${raw}" (from ${source}): expected http(s)://host[:port]`);
  }
  // Rebuild from the parsed parts: surrounding spaces, credentials, a query
  // or a #fragment in the configured url must not leak into request urls.
  return `${parsed.origin}${parsed.pathname}`.replace(/\/+$/, '');
}

// One line that says what to do: "no token: set TASKS_TOKEN or put
// tasks.config.json next to the CLI (<its folder>)", and when the kit's file is
// there without a token, why.
function missingHint(cfg) {
  const missing = [];
  if (cfg.url.value === null) missing.push('url');
  if (cfg.token.value === null) missing.push('token');
  if (missing.length === 0) return null;
  const names = missing.map((what) => (what === 'url' ? 'TASKS_URL' : 'TASKS_TOKEN'));
  let hint = `no ${missing.join(' and no ')}: set ${names.join(' and ')} or put ${KIT_CONFIG} next to the CLI (${CLI_DIR})`;
  const kit = cfg.files.find((file) => file.kit);
  if (kit.found && cfg.token.value === null) {
    // TT-62: the key the kit was fetched with is the person's; once it is where the CLI
    // looks, upgrade writes it into the kit
    hint +=
      `; the ${KIT_CONFIG} there has no token (a kit fetched with an API token carries none): ` +
      `put that token in TASKS_TOKEN or ~/${CONFIG_BASENAME}, then "node ${shellPath(join(CLI_DIR, 'tasks.mjs'))} upgrade" ` +
      'writes it into the kit';
  }
  return hint;
}

function maskToken(token) {
  return token.length > 4 ? `****${token.slice(-4)}` : '****';
}

// --------------------------------------------------------------------- kit

// The kit's version (TT-58): "kit" in the tasks.config.json next to the CLI, the
// file the kit ships (never the one in the current folder or the home file: the
// version belongs to the files in this folder). `found` false: this CLI is not
// from a kit (a checkout, a copy set up by hand), so there is nothing to compare;
// `version` null: a kit from before versions; `keyed` false: a kit fetched with an API
// token ("token": null), whose upgrade takes the key from where the CLI finds one
// (TT-62). Read once, never an error here (an unreadable file is reported where its
// url and token are needed).
let kitRead = null;

function readKit() {
  if (kitRead) return kitRead;
  const path = join(CLI_DIR, KIT_CONFIG);
  kitRead = { found: false, version: null, keyed: false, path };
  if (!existsSync(path)) return kitRead;
  try {
    const data = JSON.parse(readFileSync(path, 'utf8').replace(/^\uFEFF/, ''));
    if (data && typeof data === 'object' && !Array.isArray(data)) {
      const version = Number.isSafeInteger(data.kit) && data.kit >= 0 ? data.kit : null;
      kitRead = { found: true, version, keyed: nonEmpty(clean(data.token)), path };
    }
  } catch {
    // unreadable: not a kit this CLI can speak for
  }
  return kitRead;
}

// Stale: the server hands out a newer kit than this one, or this one has no version.
function kitStale(version, latest) {
  return Number.isInteger(latest) && (version === null || version < latest);
}

// The CLI's path as a command line can take it, in bash (Claude Code's shell, Git
// Bash on Windows) and PowerShell alike: forward slashes (a backslash is an escape
// in bash; node takes C:/... on Windows), single quotes around anything special.
function shellPath(path) {
  const forward = path.split(sep).join('/');
  return /[^A-Za-z0-9_./:~+-]/.test(forward) ? `'${forward}'` : forward;
}

// TT-62: the server's bootstrap, run from the kit folder (bash, Claude Code's shell):
// the same work as `upgrade` with no working CLI needed. `url` is the server's.
function bootstrapLine(url) {
  return `cd ${shellPath(CLI_DIR)} && curl -sSO ${url ?? '<the server>'}/agent-kit/bootstrap.mjs && node bootstrap.mjs`;
}

// The permission clause of the stale line (TT-76); the etiquette guards
// (tests/test_kit_etiquette.py, cli/test/etiquette.test.mjs) allow it once per text.
const UPDATE_PERMISSION_HOW = 'a kit update is out: ask your person before updating';

// The one stderr line of a stale kit (at most once a run, api.mjs), `url` the server
// that said so: `upgrade` first, the bootstrap when it fails; a kit without a key
// upgrades itself with the key this run found (TT-53 review R3 had sent it to its
// person instead). TT-76 (owner: a text that commands an agent reads as an injection):
// the fact, the person's permission in the `how` clause's words, then the ways; no "tell
// your person it was refreshed".
function kitNotice(version, latest, keyed = true, url = null) {
  const stale = `kit ${version ?? 'none'} is out of date (latest ${latest})`;
  const upgrade = `run "node ${shellPath(join(CLI_DIR, 'tasks.mjs'))} upgrade"`;
  const own = keyed ? '' : ` (this kit carries no key: upgrade writes the one this run uses, from TASKS_TOKEN or ~/${CONFIG_BASENAME}, into it)`;
  return `${stale}; ${UPDATE_PERMISSION_HOW}; then ${upgrade}${own}; if that fails: ${bootstrapLine(url)}`;
}

// `tasks me` / `tasks config`: "1 (latest 3, out of date)", "3 (latest)".
function kitText(version, latest) {
  const yours = version ?? 'none';
  if (!Number.isInteger(latest)) return `${yours} (latest unknown)`;
  if (kitStale(version, latest)) return `${yours} (latest ${latest}, out of date)`;
  return version === latest ? `${yours} (latest)` : `${yours} (latest ${latest})`;
}

export {
  bootstrapLine,
  clean,
  CLI_DIR,
  CONFIG_BASENAME,
  KIT_CONFIG,
  kitNotice,
  kitStale,
  shellPath,
  kitText,
  maskToken,
  missingHint,
  nonEmpty,
  normaliseUrl,
  readKit,
  resolveConfig,
};
