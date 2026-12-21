"""Reply and inline keyboards the bot attaches to its messages.

Telegram accepts only public URLs in url buttons, so url buttons are attached
only when PUBLIC_URL is https (production). In local dev (http://127.0.0.1)
the same links go out as plain text and still work.

Button labels come from app/bot/i18n/ in the person's language; the three
language buttons read the same in every language (`LANG_BUTTONS`).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from app.bot.i18n import LANG_BUTTONS, LANGS, t
from app.bot.language import LANG_CALLBACK_PREFIX
from app.users import NOTIFY_MODES, NOTIFY_OUTLETS

NOTIFY_CALLBACK_PREFIX = "notify:"
# TT-67: the second group of /notify_settings, where the notifications go (a person whose
# Teams chat is connected only): `notify_out:<telegram|teams|both>`.
NOTIFY_OUTLET_CALLBACK_PREFIX = "notify_out:"
# The chosen option on a button (the notification mode, the wizard's board and
# people). A plain check mark, not an emoji: the bot's only glyphs besides it are
# the three language flags (owner, 2026-09-24).
CURRENT_MARK = "✓"
WIZARD_CALLBACK_PREFIX = "new:"  # the /new wizard (app/bot/wizard/)
# TT-100: the "Get my sign-in link" button under `access.approved`: its tap mints a fresh
# link then, so the message never goes stale (app/bot/handlers/start_login.py).
GET_LINK_CALLBACK = "login:link"
BUTTON_TITLE_MAX = 28  # TT-39: the title on a task's Open button (/tasks, a list's, TT-79)


@dataclass(frozen=True)
class TaskButton:
    """One task of a notification list (TT-79): its "Open {id}: {title}" button, the
    /tasks keyboard's row (`title` already cut to BUTTON_TITLE_MAX). `line` is the index
    of the task's first line in the list's text: a Teams card opens the task there."""

    task_id: int
    title: str
    url: str
    line: int


def buttons_allowed(url: str) -> bool:
    return url.lower().startswith("https://")


def url_button(text: str, url: str) -> dict[str, Any]:
    """An inline keyboard with one url button."""
    return {"inline_keyboard": [[{"text": text, "url": url}]]}


def task_keyboard(lang: str, buttons: Sequence[TaskButton]) -> dict[str, Any]:
    """One url button per task, a row each, as /tasks shows them (TT-79: a list's)."""
    return {
        "inline_keyboard": [
            [
                {
                    "text": t(lang, "button.open_task_n", id=button.task_id, title=button.title),
                    "url": button.url,
                }
            ]
            for button in buttons
        ]
    }


def inline_keyboard(rows: list[list[tuple[str, str]]]) -> dict[str, Any]:
    """Callback buttons from rows of (text, callback_data)."""
    return {
        "inline_keyboard": [
            [{"text": text, "callback_data": data} for text, data in row] for row in rows
        ]
    }


def contact_keyboard(lang: str) -> dict[str, Any]:
    """A reply keyboard with one button that shares the sender's own contact."""
    return {
        "keyboard": [[{"text": t(lang, "button.share_phone"), "request_contact": True}]],
        "resize_keyboard": True,
        "one_time_keyboard": True,
    }


def get_link_keyboard(lang: str) -> dict[str, Any]:
    """One callback button that asks the bot for a fresh sign-in link."""
    return inline_keyboard([[(t(lang, "button.get_link"), GET_LINK_CALLBACK)]])


def remove_keyboard() -> dict[str, Any]:
    return {"remove_keyboard": True}


def notify_label(lang: str, mode: str) -> str:
    """What a notification mode means, as its button says it (owner, 2026-09-23 late)."""
    return t(lang, f"notify.label.{mode}")


def outlet_label(lang: str, outlets: str) -> str:
    """Where the notifications go (TT-67): Telegram, Teams, or both (the keys spelled
    out, so the dictionary guard sees each one used)."""
    if outlets == "teams":
        return t(lang, "notify.outlet.teams")
    if outlets == "both":
        return t(lang, "notify.outlet.both")
    return t(lang, "notify.outlet.telegram")


def notify_keyboard(current: str, lang: str, outlets: str | None = None) -> dict[str, Any]:
    """Three callback buttons, one per mode and row (the labels are long); the
    current one is marked. TT-67: with `outlets` (a person whose Teams chat is
    connected), a second group of three, where they go, the current one marked."""
    rows: list[list[tuple[str, str]]] = []
    for mode in NOTIFY_MODES:
        label = notify_label(lang, mode)
        if mode == current:
            label = f"{CURRENT_MARK} {label}"
        rows.append([(label, f"{NOTIFY_CALLBACK_PREFIX}{mode}")])
    if outlets is not None:
        for choice in NOTIFY_OUTLETS:
            label = outlet_label(lang, choice)
            if choice == outlets:
                label = f"{CURRENT_MARK} {label}"
            rows.append([(label, f"{NOTIFY_OUTLET_CALLBACK_PREFIX}{choice}")])
    return inline_keyboard(rows)


def language_keyboard(purpose: str) -> dict[str, Any]:
    """The three language buttons in one row: `lang:<purpose>:<code>`."""
    row = [(LANG_BUTTONS[lang], f"{LANG_CALLBACK_PREFIX}{purpose}:{lang}") for lang in LANGS]
    return inline_keyboard([row])
