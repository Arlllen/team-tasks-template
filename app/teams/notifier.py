"""`TeamsNotifier`: the outbox's `teams` outlet (TT-67), a `Notifier` over a transport.

`send(user, text, url)` loads the person's chat (`teams_links`), builds the card in
their language (app/teams/card.py) and hands it to the transport. The text is the one
app/events.py made for a `teams` row: the line without the link (the card carries the
link as its button). TT-79: `send_list(user, text, buttons)` is one part of a list, one
card, each task opened from its first line. A person with no chat, or a blocked one, is
given up at once (`TeamsNotLinkedError`, a ValueError: the outbox's "permanent"); a
transport's `TeamsError` goes back to the outbox as it is (blocked, transient, result
unknown).
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

from app.bot.keyboards import TaskButton
from app.bot.language import user_lang
from app.db import connect
from app.teams.card import build_activity, build_list_activity
from app.teams.links import get_link
from app.teams.transport import TeamsLink, TeamsTransport
from app.users import User


class TeamsNotLinkedError(ValueError):
    """The person has no Teams chat, or Teams refused it: nothing to send to."""


class TeamsNotifier:
    def __init__(self, transport: TeamsTransport, db_path: Path) -> None:
        self.transport = transport
        self.db_path = db_path

    def _chat(self, user: User) -> TeamsLink:
        conn = connect(self.db_path)
        try:
            link = get_link(conn, user.id)
        finally:
            conn.close()
        if link is None:
            raise TeamsNotLinkedError(f"user #{user.id} has no Teams chat")
        if link.blocked_at is not None:
            raise TeamsNotLinkedError(f"Teams chat blocked since {link.blocked_at}; not sent")
        return link

    def send(self, user: User, text: str, url: str | None = None) -> None:
        link = self._chat(user)
        self.transport.send(link, build_activity(text, url, user_lang(user)))

    def send_list(
        self, user: User, text: str, buttons: Sequence[TaskButton], outlet: str = "teams"
    ) -> None:
        link = self._chat(user)
        self.transport.send(link, build_list_activity(text, buttons))
