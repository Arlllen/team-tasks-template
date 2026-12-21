// tasks CLI: the HTTP requests, the safe create, the JSON error and the reply shapes.

import { randomUUID } from 'node:crypto';

import { kitNotice, kitStale, readKit } from './config.mjs';
import { ApiError, NetworkError, UsageError } from './errors.mjs';

const TIMEOUT_MS = 30000;
// TT-20a: an upload or a download of files (up to 32 MB on a slow line) gets the
// server's own upload window, 5 minutes.
const FILE_TIMEOUT_MS = 300000;
// TT-58: the kit version, sent by the CLI of a kit and said by every answer.
const KIT_HEADER = 'X-Team-Tasks-Kit';
// `tasks config` asks GET /health for it: a short wait, it is only a probe.
const PROBE_TIMEOUT_MS = 5000;

// The pause before the one retry of a create whose answer was lost (TT-42).
const RETRY_PAUSE_MS = 500;
const IDEMPOTENCY_KEY = /^[\x21-\x7e]{1,64}$/;

// Whether the last request that failed was a write (POST, PATCH, PUT, DELETE):
// only a write can leave its result unknown.
let lastWrite = false;

// TT-58: the kit version the server said last (null: none said yet); whether the
// one stale line was written this run, and whether it may be (`upgrade` says it
// itself).
let serverKit = null;
let kitNoticed = false;
let kitNoticeOn = true;

function latestKit() {
  return serverKit;
}

function quietKitNotice() {
  kitNoticeOn = false;
}

// Reads the header of an answer; the first one of a run that shows a newer kit than
// this one (or this kit has no version) writes ONE line on stderr, never stdout. `url`
// is the server that answered (TT-62: the line names its bootstrap).
function noteKit(res, url) {
  const raw = res.headers.get(KIT_HEADER);
  if (raw === null || !/^\d{1,6}$/.test(raw.trim())) return;
  serverKit = Number(raw.trim());
  const kit = readKit();
  if (!kit.found || kitNoticed || !kitNoticeOn || !kitStale(kit.version, serverKit)) return;
  kitNoticed = true;
  process.stderr.write(`${kitNotice(kit.version, serverKit, kit.keyed, url)}\n`);
}

// `tasks config`: the server's kit version from GET /health (no token sent), or null
// when it cannot be had; never an error.
async function probeKit(url) {
  try {
    const res = await fetch(`${url}/health`, {
      headers: { Accept: 'application/json' },
      redirect: 'manual',
      signal: AbortSignal.timeout(PROBE_TIMEOUT_MS),
    });
    await res.text();
    noteKit(res, url);
  } catch {
    // unreachable: the kit line says the latest is unknown
  }
  return serverKit;
}

// --------------------------------------------------------------------- http

function snippet(text) {
  const flat = String(text ?? '').replace(/\s+/g, ' ').trim();
  return flat.length > 200 ? `${flat.slice(0, 200)}...` : flat;
}

function describeNetworkError(err, timeoutMs = TIMEOUT_MS) {
  if (err && (err.name === 'TimeoutError' || err.name === 'AbortError')) {
    return `no answer within ${timeoutMs / 1000}s`;
  }
  const cause = err && err.cause;
  if (cause) return String(cause.message || cause.code || cause);
  return String((err && err.message) || err);
}

// Failures that happen before a request leaves the machine: the server never saw it.
const NOT_SENT = new Set(['ECONNREFUSED', 'ENOTFOUND', 'EAI_AGAIN', 'EADDRNOTAVAIL', 'ENETUNREACH', 'EHOSTUNREACH']);

function reachedServer(err) {
  const cause = err && err.cause;
  const code = cause && (cause.code || (cause.cause && cause.cause.code));
  if (code && NOT_SENT.has(code)) return false;
  // Node's fetch refuses some ports outright ("bad port"): nothing was sent either.
  return !/bad port/i.test(String((cause && cause.message) || ''));
}

// `noContent`: the only good answer is 204 with no body (DELETE); returns null.
// `headers`: extra request headers (TT-42: Idempotency-Key).
// TT-20a: `form`, a FormData sent as multipart (fetch writes the boundary; a FormData
// may be sent again, the retry of `createOnce`); `raw`: the answer's bytes, not JSON,
// as {bytes, headers} (a file of GET /files/{id}); both wait FILE_TIMEOUT_MS.
async function request(cfg, method, path, { query, body, form, raw = false, noContent = false, headers: extra = {} } = {}) {
  let url = cfg.url + path;
  const qs = query ? query.toString() : '';
  if (qs) url += `?${qs}`;
  const headers = { Authorization: `Bearer ${cfg.token}`, Accept: raw ? '*/*' : 'application/json', ...extra };
  const kit = readKit();
  if (kit.version !== null) headers[KIT_HEADER] = String(kit.version);
  lastWrite = method !== 'GET';
  const timeoutMs = form !== undefined || raw ? FILE_TIMEOUT_MS : TIMEOUT_MS;
  // Never follow redirects: fetch would turn a POST into a GET (a "created"
  // task that was never written) or drop Authorization on a cross-origin hop.
  const init = { method, headers, redirect: 'manual', signal: AbortSignal.timeout(timeoutMs) };
  if (form !== undefined) {
    init.body = form;
  } else if (body !== undefined) {
    headers['Content-Type'] = 'application/json';
    init.body = JSON.stringify(body);
  }
  let res;
  let text;
  let bytes = null;
  try {
    res = await fetch(url, init);
    if (raw && res.ok) {
      bytes = Buffer.from(await res.arrayBuffer());
      text = '';
    } else {
      text = await res.text();
    }
  } catch (err) {
    throw new NetworkError(url, describeNetworkError(err, timeoutMs), { reached: reachedServer(err) });
  }
  noteKit(res, cfg.url);
  if (bytes !== null && !(res.status >= 300 && res.status < 400)) return { bytes, headers: res.headers };
  if (res.status >= 300 && res.status < 400) {
    const location = res.headers.get('location');
    let target = '(no Location header)';
    if (location) {
      try {
        target = new URL(location, url).href;
      } catch {
        target = location;
      }
    }
    throw new ApiError(
      'redirect_not_followed',
      `${method} ${url} answered ${res.status} -> ${target}; ` +
        'TASKS_URL must be the final https origin of the server (redirects are not followed)',
    );
  }
  let data;
  let parsed = false;
  try {
    data = JSON.parse(text);
    parsed = true;
  } catch {
    // not JSON; handled below
  }
  if (!res.ok) {
    const e = parsed && data && typeof data === 'object' ? data.error : undefined;
    const details = { status: res.status, retryAfter: res.headers.get('retry-after'), body: parsed ? data : null };
    if (e && typeof e === 'object' && typeof e.code === 'string') {
      throw new ApiError(e.code, typeof e.message === 'string' ? e.message : '', details);
    }
    throw new ApiError(`http_${res.status}`, snippet(text) || res.statusText || 'request failed', details);
  }
  if (noContent) {
    if (res.status !== 204) {
      throw new ApiError(
        'bad_response',
        `${method} ${url} answered ${res.status}, expected 204 with no body: ${snippet(text) || '(empty body)'}`,
      );
    }
    return null;
  }
  if (!parsed) {
    throw new ApiError('bad_response', `${method} ${url} did not return JSON: ${snippet(text) || '(empty body)'}`);
  }
  return data;
}

// Whether trying the same request again later may work: the network, the
// server's own failures (5xx) and "too many requests" (429).
function retryable(err) {
  if (err instanceof NetworkError) return true;
  return err instanceof ApiError && err.status !== null && (err.status === 429 || err.status >= 500);
}

// Whether a failed write may have happened all the same: the request left and
// no answer came back (a lost connection, a timeout), or a 5xx (a proxy in
// front of the app cannot know). Only a write can leave its result unknown.
function resultUnknown(err) {
  if (!lastWrite) return false;
  if (err instanceof NetworkError) return err.reached;
  return err instanceof ApiError && err.status !== null && err.status >= 500;
}

function checkKey(raw) {
  if (!IDEMPOTENCY_KEY.test(raw)) {
    throw new UsageError(`--idempotency-key must be 1-64 visible ASCII characters, got "${raw}"`);
  }
  return raw;
}

// A create that is safe to repeat (TT-42): the run's Idempotency-Key (a new
// one, or --idempotency-key) goes with the request and with its one retry
// after a lost answer (a network error or a 5xx), so the server gives the
// first result again instead of creating a second task or comment. When the
// retry fails too, the error carries the key (`idempotencyKey`), so the same
// run can be repeated safely later with --idempotency-key.
// TT-20a: `form` (a FormData) instead of `body` for a multipart create (files); the
// server fingerprints the files by name, size and sha256, so the retry matches.
async function createOnce(ctx, cfg, path, body, { form } = {}) {
  const key = ctx.values['idempotency-key'] ?? randomUUID();
  const headers = { 'Idempotency-Key': key };
  const payload = form === undefined ? { body, headers } : { form, headers };
  let unknown = false;
  try {
    return await request(cfg, 'POST', path, payload);
  } catch (err) {
    if (!retryable(err) || (err instanceof ApiError && err.status === 429)) throw err;
    unknown = resultUnknown(err);
  }
  await new Promise((resolve) => setTimeout(resolve, RETRY_PAUSE_MS));
  try {
    return await request(cfg, 'POST', path, payload);
  } catch (err) {
    err.idempotencyKey = key;
    err.resultUnknown = unknown || resultUnknown(err);
    throw err;
  }
}

// The JSON error of --json (TT-42): the same five keys whatever went wrong,
// plus what helps the next step (the HTTP status, Retry-After, the current
// task of a `stale`, the key to repeat a create with).
function errorJson(err) {
  if (err instanceof UsageError) {
    return { ok: false, code: 'usage', message: err.message, retryable: false, result_unknown: false };
  }
  if (err instanceof ApiError || err instanceof NetworkError) {
    const network = err instanceof NetworkError;
    const out = {
      ok: false,
      code: network ? 'network' : err.code,
      message: network ? `cannot reach ${err.url}: ${err.message}` : err.message,
      retryable: retryable(err),
      result_unknown: err.resultUnknown ?? resultUnknown(err),
    };
    if (!network && err.status !== null) out.status = err.status;
    if (!network && err.retryAfter !== null) out.retry_after = err.retryAfter;
    if (!network && err.code === 'stale' && err.body && typeof err.body.task === 'object') out.task = err.body.task;
    // TT-86b: a delete's family now, the numbers to ask about again
    if (!network && err.code === 'confirm_stale' && err.body && typeof err.body.goes_with_it === 'object') out.goes_with_it = err.body.goes_with_it;
    if (err.idempotencyKey && out.result_unknown) out.idempotency_key = err.idempotencyKey;
    return out;
  }
  return { ok: false, code: 'internal', message: String((err && err.message) || err), retryable: false, result_unknown: false };
}

// Minimal reply shapes: the fields every object must have, by type ("users"
// is a list of user objects, e.g. a task's assignees). Other fields may be
// missing or null; the human output prints "-" for them.
const SHAPES = {
  task: { name: 'task', fields: { id: 'int', title: 'string', status: 'string', assignees: 'users' } },
  comment: { name: 'comment', fields: { id: 'int', body: 'string' } },
  // TT-20a: an Attachment (POST /api/tasks/{id}/attachments, a comment's `attachments`)
  attachment: { name: 'attachment', fields: { id: 'int', filename: 'string', size: 'int', url: 'string' } },
  user: { name: 'user', fields: { id: 'int', name: 'string' } },
  board: { name: 'board', fields: { slug: 'string', name: 'string', open_count: 'int' } },
  // TT-57: a person of GET /api/load
  load: { name: 'person', fields: { id: 'int', name: 'string', open: 'int', overdue: 'int', boards: 'list', tasks: 'list' } },
  // TT-21: a hit of GET /api/search (its `task` is checked as a task) and a link of GET
  // /api/tasks/{id}/links
  hit: { name: 'hit', fields: { where: 'string', at: 'string', links: 'list' } },
  link: { name: 'link', fields: { kind: 'string', where: 'string', found_at: 'string' } },
};

const FIELD_TYPES = {
  int: (v) => Number.isInteger(v),
  string: (v) => typeof v === 'string',
  users: (v) => Array.isArray(v) && v.every((p) => hasShape(p, SHAPES.user)),
  list: (v) => Array.isArray(v),
};

function hasShape(value, shape) {
  return (
    value !== null &&
    typeof value === 'object' &&
    !Array.isArray(value) &&
    Object.entries(shape.fields).every(([key, type]) => FIELD_TYPES[type](value[key]))
  );
}

function shapeText(shape) {
  const fields = Object.entries(shape.fields).map(([key, type]) => (type === 'users' ? `${key}: [${shapeText(SHAPES.user)}]` : key));
  return `{${fields.join(', ')}}`;
}

// A task of the old single-assignee API (before 2026-09-23) names the real
// cause: the server is older than this CLI.
function oldShapeHint(value) {
  const old = value !== null && typeof value === 'object' && 'assignee' in value && !Array.isArray(value.assignees);
  return old ? ' (it has the old single "assignee" field: the server predates the multi-assignee API)' : '';
}

// A single object from a 2xx reply, or bad_response (exit 1).
function expectObject(data, shape, what) {
  if (!hasShape(data, shape)) {
    throw new ApiError(
      'bad_response',
      `expected a ${shape.name} ${shapeText(shape)} from ${what}, got: ${snippet(JSON.stringify(data))}${oldShapeHint(data)}`,
    );
  }
  return data;
}

// A {key: [objects]} reply, or bad_response (exit 1).
function listFrom(data, key, shape) {
  if (!data || typeof data !== 'object' || !Array.isArray(data[key])) {
    throw new ApiError('bad_response', `expected {"${key}": [...]} from the server`);
  }
  const bad = data[key].findIndex((item) => !hasShape(item, shape));
  if (bad !== -1) {
    throw new ApiError(
      'bad_response',
      `${key}[${bad}] is not a ${shape.name} ${shapeText(shape)}: ${snippet(JSON.stringify(data[key][bad]))}` +
        oldShapeHint(data[key][bad]),
    );
  }
  return data[key];
}

export {
  checkKey,
  createOnce,
  errorJson,
  expectObject,
  latestKit,
  listFrom,
  probeKit,
  quietKitNotice,
  request,
  SHAPES,
  snippet,
};
