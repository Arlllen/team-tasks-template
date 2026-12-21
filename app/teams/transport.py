"""The Teams transport seam (TT-67 part 1): what a Teams send needs and how it fails.

`TeamsTransport.send(link, activity)` delivers one Bot Framework activity (the card,
app/teams/card.py) into one person's chat with our Teams bot, addressed by the
conversation reference Teams gave on that chat's first activity (`TeamsLink`, a
`teams_links` row). Raising means "not delivered": a `TeamsError` says how, in the
terms the outbox needs (app/events.py `_failure_kind`):

- `blocked`: 403 with the sub-code `MessageWritesBlocked` (the person blocked or
  uninstalled the bot): the link is stamped and the person's `teams` rows given up;
- `maybe_sent`: the request may have reached Microsoft and only its answer was lost:
  given up "result unknown", never resent;
- `transient`: could not connect, 412, 429, 502, 504 (Microsoft's "must be retried")
  and any other 5xx: retried by the outbox after 1, 5, 30 minutes;
- anything else (another 4xx): given up at once.

Part 1 has no client to Microsoft: the tests' recording fake (tests/teams_fakes.py) is
the transport, and `LogTeamsTransport` the local runs' (it writes the card's line to the
log, the Teams twin of `LogNotifier`). Part 2 adds `app/teams/client.py` (the token and
`POST <serviceUrl>/v3/conversations/<id>/activities`, plain httpx).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, Protocol

log = logging.getLogger(__name__)

# Teams' answer when the person blocked or uninstalled the bot (403).
BLOCKED_SUB_CODE = "MessageWritesBlocked"
# "In addition to retrying error code 429, error codes 412, 502, and 504 must also be
# retried" (Microsoft Learn, Rate limiting for agents).
RETRY_STATUSES: frozenset[int] = frozenset({412, 429, 502, 504})


@dataclass(frozen=True)
class TeamsLink:
    """One person's chat with our Teams bot (a `teams_links` row): where a card goes."""

    user_id: int
    aad_object_id: str
    conversation_id: str
    service_url: str
    tenant_id: str
    linked_at: str
    blocked_at: str | None = None


class TeamsError(Exception):
    """A Teams send failed. `status` is None when the request never got an answer
    (could not connect, or `maybe_sent`); `sub_code` is Teams' own (`MessageWritesBlocked`)."""

    def __init__(
        self,
        status: int | None,
        sub_code: str | None = None,
        *,
        maybe_sent: bool = False,
        description: str = "",
    ) -> None:
        detail = f"{status or 'network'}" + (f", {sub_code}" if sub_code else "")
        super().__init__(
            f"Teams send failed ({detail})" + (f": {description}" if description else "")
        )
        self.status = status
        self.sub_code = sub_code
        self.maybe_sent = maybe_sent
        self.description = description

    @property
    def blocked(self) -> bool:
        """The person blocked or uninstalled the bot: nothing more goes to that chat."""
        return self.status == 403 and self.sub_code == BLOCKED_SUB_CODE

    @property
    def transient(self) -> bool:
        """Worth another try later: no answer at all (not `maybe_sent`), 412 / 429 /
        502 / 504, or any other 5xx. Another 4xx is final."""
        if self.status is None:
            return not self.maybe_sent
        return self.status in RETRY_STATUSES or self.status >= 500


class TeamsTransport(Protocol):
    """Sends one activity into one person's Teams chat; raises `TeamsError` (or anything
    else) when it was not delivered."""

    def send(self, link: TeamsLink, activity: dict[str, Any]) -> None: ...


class LogTeamsTransport:
    """Local runs only (`TEAMS_TRANSPORT=log` with an http PUBLIC_URL, app/teams/setup.py):
    each card's line goes to the log instead of Microsoft, as `LogNotifier` does for
    Telegram. Never on an https deployment."""

    def send(self, link: TeamsLink, activity: dict[str, Any]) -> None:
        log.info("teams card to user #%d: %s", link.user_id, activity.get("summary", ""))
