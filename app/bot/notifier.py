"""`TelegramNotifier`: the `Notifier` (app/events.py) that sends through the bot.

`dispatch_events()` runs in a worker thread and calls `send()` synchronously;
`send()` runs the async client on its own short-lived event loop. A failed
send raises, which leaves the event's `notified_at` empty (see app/events.py).
The texts themselves are made in app/events.py `_text_for`, in the recipient's
language: a change held for its person's minute as its whole fold, `format_fold`, a
comment or a mention by `format_message`; the "Open task" button follows the same
language. TT-79: a list (one person's several tasks at their minute's end, app/events.py
`list_message`) goes through `send_list`, one "Open {id}: {title}" button per task
(the /tasks keyboard's rows) on an https link.
"""

from __future__ import annotations

import asyncio
from collections.abc import Coroutine, Sequence
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from app.bot.client import BotApi
from app.bot.i18n import t
from app.bot.keyboards import TaskButton, buttons_allowed, task_keyboard, url_button
from app.bot.language import user_lang
from app.users import User


def run_sync[T](coro: Coroutine[Any, Any, T]) -> T:
    """Run a coroutine to completion from synchronous code.

    In a thread without an event loop (FastAPI background tasks, tests) this is
    `asyncio.run`; inside a running loop it hops to a fresh thread instead of
    deadlocking that loop.
    """
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)
    with ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(asyncio.run, coro).result()


class TelegramNotifier:
    def __init__(self, api: BotApi) -> None:
        self.api = api

    def send(self, user: User, text: str, url: str | None = None) -> None:
        if user.telegram_id is None:
            raise ValueError(f"user #{user.id} has no telegram id")
        markup = None
        if url and buttons_allowed(url):
            markup = url_button(t(user_lang(user), "button.open_task"), url)
        run_sync(self.api.send_message(user.telegram_id, text, reply_markup=markup))

    def send_markup(self, user: User, text: str, markup: dict[str, Any]) -> None:
        """One message with the caller's buttons (TT-100: `access.approved`'s)."""
        if user.telegram_id is None:
            raise ValueError(f"user #{user.id} has no telegram id")
        run_sync(self.api.send_message(user.telegram_id, text, reply_markup=markup))

    def send_list(
        self, user: User, text: str, buttons: Sequence[TaskButton], outlet: str = "telegram"
    ) -> None:
        """One part of a list: plain text, one Open button per task (https links only;
        on an http PUBLIC_URL the text carries the links)."""
        if user.telegram_id is None:
            raise ValueError(f"user #{user.id} has no telegram id")
        markup = None
        if buttons and all(buttons_allowed(button.url) for button in buttons):
            markup = task_keyboard(user_lang(user), buttons)
        run_sync(self.api.send_message(user.telegram_id, text, reply_markup=markup))
