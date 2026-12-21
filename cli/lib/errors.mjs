// tasks CLI: the three errors every module throws (split from tasks.mjs, TT-49).

class UsageError extends Error {}

// `status`: the HTTP status (null when the CLI itself refused the reply);
// `retryAfter`: the Retry-After header; `body`: the whole error reply (a 409
// `stale` carries the current `task`).
class ApiError extends Error {
  constructor(code, message, { status = null, retryAfter = null, body = null } = {}) {
    super(message);
    this.code = code;
    this.status = status;
    this.retryAfter = retryAfter;
    this.body = body;
  }
}

// `reached`: false when the request certainly never got to the server (the
// connection was refused, the name did not resolve); a write that failed
// otherwise may have happened.
class NetworkError extends Error {
  constructor(url, detail, { reached = true } = {}) {
    super(detail);
    this.url = url;
    this.reached = reached;
  }
}

export {
  ApiError,
  NetworkError,
  UsageError,
};
