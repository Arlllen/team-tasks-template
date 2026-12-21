"""What every write of the service layer shares (TT-42, safe writes for agents).

The guarantees live in the service functions (`app/tasks.py`, `app/comments.py`),
not in the routes, so every door (the REST routes, the bot's wizard, the MCP
adapter of TT-45) gets the same ones by calling the same function:

- a `WriteResult` is the answer, built inside the write's own transaction:
  what it says is what is on disk, and nothing that can fail runs after the
  commit (writer-ide's lesson: never answer an error after the commit);
- a `Dispatcher` kicks the delivery of the write's notifications after the
  commit; the deliveries themselves were queued in the same transaction
  (`app/events.py`, the outbox), so a lost kick only delays them;
- `check_fields` / `check_params` refuse a key or a query parameter the
  contract does not name (400 `unknown_field` / `unknown_param`, with the
  closest name as a hint) instead of ignoring it: an agent's typo must fail,
  not answer 200 and change nothing;
- `expected_revision` and `parse_idempotency_key` read the two optional
  guards; a guard of the wrong type is an error, never silently "absent".
"""

from __future__ import annotations

import difflib
import logging
import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.db import is_row_id
from app.errors import ApiError, bad_request
from app.events import Notifier, _describe, dispatch_events

log = logging.getLogger(__name__)

# The longest name echoed back in a refusal: the message must stay one line.
_NAME_ECHO_MAX = 40
IDEMPOTENCY_KEY_MAX = 64
_KEY_RE = re.compile(r"[\x21-\x7e]{1,64}")
_IF_MATCH_RE = re.compile(r'"([0-9]{1,19})"|([0-9]{1,19})')


@dataclass(frozen=True)
class WriteResult:
    """A service write's answer: the response body and status, the events it wrote
    (empty on a replay), and whether it is a stored answer given again."""

    body: dict[str, Any]
    status: int = 200
    event_ids: tuple[int, ...] = ()
    replayed: bool = False


@dataclass(frozen=True)
class Dispatcher:
    """Delivers a write's notifications once the write has committed.

    `defer` schedules the delivery for later (FastAPI's `BackgroundTasks.add_task`:
    after the response); without it the delivery runs at once. Either way a
    failure is logged, never raised: the write is committed and its deliveries
    wait in the outbox for the retry loop.
    """

    db_path: Path
    notifier: Notifier
    public_url: str | None = None
    defer: Callable[..., Any] | None = None

    def dispatch(self, event_ids: Sequence[int]) -> None:
        if not event_ids:
            return
        ids = list(event_ids)
        try:
            if self.defer is not None:
                self.defer(dispatch_events, self.db_path, ids, self.notifier, self.public_url)
            else:
                dispatch_events(self.db_path, ids, self.notifier, self.public_url)
        except Exception as exc:
            log.error(
                "events %s: dispatch failed (%s); the retry loop takes them", ids, _describe(exc)
            )


def _echo(name: str) -> str:
    return name if len(name) <= _NAME_ECHO_MAX else name[: _NAME_ECHO_MAX - 3] + "..."


def _closest(name: str, known: Sequence[str]) -> str | None:
    for candidate in known:
        if candidate.casefold() == name.casefold():
            return candidate
    close = difflib.get_close_matches(name, list(known), n=1, cutoff=0.6)
    return close[0] if close else None


def _refusal(
    what: str, unknown: Iterable[str], known: Sequence[str], hints: Mapping[str, str]
) -> str:
    parts: list[str] = []
    for name in unknown:
        text = f'"{_echo(name)}" is not a {what}'
        close = _closest(name, known)
        if name in hints:
            text += f": {hints[name]}."
        elif close is not None:
            text += f'; did you mean "{close}"?'
        else:
            text += "."
        parts.append(text)
    listed = ", ".join(known) if known else "none"
    return f"{' '.join(parts)} The {what}s: {listed}."


def check_fields(
    body: Mapping[str, object], known: Sequence[str], hints: Mapping[str, str] | None = None
) -> None:
    """400 `unknown_field` naming every key of `body` that is not in `known`.

    `hints` says what to send instead for a key a client may echo from a GET
    (`position` -> move with `after`); any other key gets the closest known
    name, when there is one: `"statuss" is not a field; did you mean "status"?`.
    """
    unknown = [key for key in body if key not in known]
    if unknown:
        raise ApiError(400, "unknown_field", _refusal("field", unknown, known, hints or {}))


def check_params(names: Iterable[str], known: Sequence[str]) -> None:
    """400 `unknown_param` for a query parameter a list endpoint does not take, and
    400 `bad_request` for one given twice (`?board=a&board=b` would otherwise be read
    as one of them, silently: review SF6). `names` are the parameters as sent,
    repeats included (`request.query_params.multi_items()`)."""
    sent = list(names)
    unknown = [name for name in dict.fromkeys(sent) if name not in known]
    if unknown:
        raise ApiError(400, "unknown_param", _refusal("parameter", unknown, known, {}))
    repeated = [name for name in dict.fromkeys(sent) if sent.count(name) > 1]
    if repeated:
        raise bad_request(
            "bad_request", f'"{_echo(repeated[0])}" is given more than once: send it once'
        )


def expected_revision(body: Mapping[str, object], if_match: str | None) -> int | None:
    """The revision a PATCH says it read: `revision` in the body or `If-Match: "<n>"`.

    None when neither is given (the old, unguarded PATCH). Anything that is not
    a positive integer is 400 `bad_request` (null included: "no revision" is
    leaving it out), and so are the two disagreeing.
    """
    from_body: int | None = None
    if "revision" in body:
        value = body["revision"]
        if not is_row_id(value):
            raise bad_request(
                "bad_request", "revision must be the task's revision as you read it (an integer)"
            )
        from_body = value
    from_header: int | None = None
    if if_match is not None:
        match = _IF_MATCH_RE.fullmatch(if_match.strip())
        digits = (match.group(1) or match.group(2)) if match else None
        if digits is None or not is_row_id(int(digits)):
            raise bad_request("bad_request", 'If-Match must be the revision you read, as "<n>"')
        from_header = int(digits)
    if from_body is not None and from_header is not None and from_body != from_header:
        raise bad_request(
            "bad_request", f"revision {from_body} and If-Match {from_header} disagree; send one"
        )
    return from_body if from_body is not None else from_header


def parse_idempotency_key(raw: str | None) -> str | None:
    """The `Idempotency-Key` header: None when absent, else 1-64 visible ASCII characters."""
    if raw is None:
        return None
    if not _KEY_RE.fullmatch(raw):
        raise bad_request(
            "bad_request",
            f"Idempotency-Key must be 1-{IDEMPOTENCY_KEY_MAX} visible ASCII characters "
            "(a new random one per operation, the same one on its retries)",
        )
    return raw
