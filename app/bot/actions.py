"""What a handler returns: the actions to perform, and the context it works in.

Handlers are synchronous and only touch the database; `process_update()` in
app/bot/handlers/dispatch.py performs the actions afterwards, one by one.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from typing import Any

from app.bot.access import Sender
from app.bot.i18n import DEFAULT_LANG, t
from app.config import Settings
from app.users import User


@dataclass(frozen=True)
class SendMessage:
    chat_id: int
    text: str
    reply_markup: dict[str, Any] | None = None
    parse_mode: str | None = None


@dataclass(frozen=True)
class SendDocument:
    chat_id: int
    filename: str
    content: bytes
    caption: str


@dataclass(frozen=True)
class AnswerCallback:
    callback_query_id: str
    text: str | None = None


@dataclass(frozen=True)
class EditMessage:
    chat_id: int
    message_id: int
    text: str
    reply_markup: dict[str, Any] | None = None


@dataclass(frozen=True)
class SetChatCommands:
    """The "/" menu of one chat in one language (setMyCommands, BotCommandScopeChat)."""

    chat_id: int
    lang: str


@dataclass(frozen=True)
class DispatchEvents:
    """Notify about committed task events, as the API does after a write."""

    event_ids: tuple[int, ...]


@dataclass(frozen=True)
class FetchAvatar:
    """Fetch and store the person's Telegram profile photo (TT-14, app/bot/avatars.py)."""

    user_id: int
    telegram_id: int


@dataclass(frozen=True)
class SaveTelegramFile:
    """TT-20c: fetch a file a person sent to the bot and store it on a task
    (app/bot/handlers/attach.py `save_telegram_file`): `as_comment` (a reply to a
    task's message or to `/attach`) makes one comment whose text is the caption, or
    empty; otherwise it is the task-level file of a task the /new wizard has just
    created, told to nobody (the create's own message is enough). `filename` None: a
    document that came without a name (20a names it by its type)."""

    user_id: int
    task_id: int
    chat_id: int
    message_id: int
    file_id: str
    filename: str | None
    caption: str | None
    as_comment: bool
    lang: str = DEFAULT_LANG  # the language of the answer

    @property
    def idempotency_key(self) -> str:
        """One key per Telegram message: a re-delivered update, or a second press of
        the speed bump's button, replays the first save instead of storing twice."""
        return telegram_key(self.chat_id, self.message_id)


def telegram_key(chat_id: int, message_id: int) -> str:
    """The Idempotency-Key of the file a Telegram message carries (TT-20c)."""
    return f"tg-{chat_id}-{message_id}"


Action = (
    SendMessage
    | SendDocument
    | AnswerCallback
    | EditMessage
    | SetChatCommands
    | DispatchEvents
    | FetchAvatar
    | SaveTelegramFile
)


@dataclass
class Ctx:
    conn: sqlite3.Connection
    settings: Settings
    chat_id: int
    sender: Sender
    user: User | None
    lang: str = DEFAULT_LANG  # the language of every reply (app/bot/language.py)

    def reply(self, text: str, **kwargs: Any) -> SendMessage:
        return SendMessage(self.chat_id, text, **kwargs)

    def t(self, key: str, /, **values: object) -> str:
        """A text in the language of this conversation (app/bot/i18n/)."""
        return t(self.lang, key, **values)
