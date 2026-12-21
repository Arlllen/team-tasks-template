"""The Teams card of one notification (TT-67): the Telegram line, as a card.

One Bot Framework message activity carrying one Adaptive Card (version 1.4):

- the text app/events.py `_text_for` makes for the person (`format_message` or a
  fold's `format_fold`, without the link line: `public_url=None`), in their language,
  as a `RichTextBlock` of `TextRun`s, one run per line. Never a `TextBlock`: a
  TextBlock reads a Markdown subset and `{{DATE(...)}}`, so a title like `**Q4**`, a
  comment `[click](https://x)` or a line starting `- ` would turn into formatting or a
  disguised link; a TextRun shows the team's words as they were typed;
- an `Action.OpenUrl` titled `button.open_task` in the person's language when the
  task's link is https (Telegram's rule, app/bot/keyboards.py `buttons_allowed`), else
  the link as the last run (local runs);
- `summary` = the text: what the Teams banner can show instead of "sent a card".

Nothing else on the card. TT-79: a list's part (one actor's burst, app/events.py
`list_message`) is one card too, `build_list_activity`: the header and each task's lines
as TextRuns, the task's first run opening it (`selectAction`, an https link; else the
link as the run after the task's lines), `summary` = the header.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from app.bot.i18n import t
from app.bot.keyboards import TaskButton, buttons_allowed

CARD_VERSION = "1.4"
CARD_CONTENT_TYPE = "application/vnd.microsoft.card.adaptive"


def _run(text: str) -> dict[str, Any]:
    return {"type": "TextRun", "text": text}


def build_card(text: str, url: str | None, lang: str) -> dict[str, Any]:
    """The Adaptive Card: the lines as TextRuns, the Open button or the link's run."""
    lines = text.split("\n")
    inlines = [_run(lines[0]), *(_run("\n" + line) for line in lines[1:])]
    card: dict[str, Any] = {"type": "AdaptiveCard", "version": CARD_VERSION}
    if url and buttons_allowed(url):
        card["body"] = [{"type": "RichTextBlock", "inlines": inlines}]
        card["actions"] = [
            {"type": "Action.OpenUrl", "title": t(lang, "button.open_task"), "url": url}
        ]
        return card
    if url:
        inlines.append(_run("\n" + url))
    card["body"] = [{"type": "RichTextBlock", "inlines": inlines}]
    return card


def build_activity(text: str, url: str | None, lang: str) -> dict[str, Any]:
    """The message activity a transport sends: the card as its one attachment."""
    return {
        "type": "message",
        "summary": text,
        "attachments": [{"contentType": CARD_CONTENT_TYPE, "content": build_card(text, url, lang)}],
    }


def build_list_card(text: str, buttons: Sequence[TaskButton]) -> dict[str, Any]:
    """A list's part: a TextRun per line; the run of each task's first line (the button's
    `line`) opens the task on an https link, else the link follows the task's lines."""
    lines = text.split("\n")
    starts = {button.line: button for button in buttons}
    ordered = sorted(buttons, key=lambda button: button.line)
    # the last line of each task: the line before the next task's first, or the text's last
    ends = {
        (ordered[i + 1].line - 1 if i + 1 < len(ordered) else len(lines) - 1): button
        for i, button in enumerate(ordered)
    }
    inlines: list[dict[str, Any]] = []
    for index, line in enumerate(lines):
        run = _run(line if index == 0 else "\n" + line)
        opens = starts.get(index)
        if opens is not None and buttons_allowed(opens.url):
            run["selectAction"] = {"type": "Action.OpenUrl", "url": opens.url}
        inlines.append(run)
        closes = ends.get(index)
        if closes is not None and not buttons_allowed(closes.url):
            inlines.append(_run("\n" + closes.url))
    return {
        "type": "AdaptiveCard",
        "version": CARD_VERSION,
        "body": [{"type": "RichTextBlock", "inlines": inlines}],
    }


def build_list_activity(text: str, buttons: Sequence[TaskButton]) -> dict[str, Any]:
    """The activity of a list's part: its card, `summary` = the header (the first line)."""
    return {
        "type": "message",
        "summary": text.split("\n", 1)[0],
        "attachments": [
            {"contentType": CARD_CONTENT_TYPE, "content": build_list_card(text, buttons)}
        ],
    }
