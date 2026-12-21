// The one door to the server (docs/API.md). Same-origin fetch with the session
// cookie; every failure becomes an ApiError carrying the contract's error code.

export class ApiError extends Error {
  constructor(status, code, message, retryAfter = null, task = null, goesWithIt = null) {
    super(message || code);
    this.status = status;
    this.code = code;
    this.retryAfter = retryAfter; // TT-31: a 429's Retry-After header (seconds, as the server sent it)
    this.task = task; // TT-42: a 409 `stale` carries the task as it is now
    this.goesWithIt = goesWithIt; // TT-63: a delete's 409 `confirm_stale` carries what would go now { subtasks, comments, files }
  }
}

async function failure(response) {
  let data = null;
  try {
    data = await response.json();
  } catch {
    data = null;
  }
  const error = (data && data.error) || {};
  const task = data && data.task && typeof data.task === 'object' ? data.task : null;
  const goes = data && data.goes_with_it && typeof data.goes_with_it === 'object' ? data.goes_with_it : null;
  const err = new ApiError(response.status, error.code || 'error', error.message || response.statusText, response.headers.get('Retry-After'), task, goes);
  if (data && Number.isInteger(data.tasks)) err.tasks = data.tasks; // TT-104: a refusal's count (`board_in_use`)
  return err;
}

// `headers` (TT-42): extra request headers, e.g. a create's Idempotency-Key.
export async function api(method, path, body, headers = null) {
  const init = { method, credentials: 'same-origin', headers: { Accept: 'application/json', ...(headers || {}) } };
  if (body !== undefined) {
    init.headers['Content-Type'] = 'application/json';
    init.body = JSON.stringify(body);
  }
  return answered(path, init);
}

// TT-20b: a multipart write (files; a comment with files): the browser writes the
// Content-Type with its boundary, so none is set here; the same answers and ApiError as api().
export async function apiForm(method, path, form, headers = null) {
  return answered(path, { method, credentials: 'same-origin', headers: { Accept: 'application/json', ...(headers || {}) }, body: form });
}

// One request: the JSON answer (null for a 204 or no body), else the ApiError.
async function answered(path, init) {
  let response;
  try {
    response = await fetch(path, init);
  } catch (err) {
    throw new ApiError(0, 'network', String((err && err.message) || err));
  }
  if (response.status === 204) return null;
  if (!response.ok) throw await failure(response);
  try {
    return await response.json();
  } catch {
    return null;
  }
}

// A file from the server (TT-31: the agent kit zip): the bytes and the
// Content-Disposition header, or the same ApiError as api() above.
export async function apiFile(path) {
  let response;
  try {
    response = await fetch(path, { credentials: 'same-origin' });
  } catch (err) {
    throw new ApiError(0, 'network', String((err && err.message) || err));
  }
  if (!response.ok) throw await failure(response);
  return { blob: await response.blob(), disposition: response.headers.get('Content-Disposition') };
}

// Query string from an object, skipping empty values.
export function query(params) {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value !== undefined && value !== null && value !== '') search.set(key, String(value));
  }
  const text = search.toString();
  return text ? `?${text}` : '';
}
