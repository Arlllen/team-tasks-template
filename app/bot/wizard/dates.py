"""Deadlines in the /new wizard: a typed date or day word read, a date shown."""

from __future__ import annotations

import re
from datetime import date, timedelta

from app.bot.i18n import DAY_PREFIXES, DEFAULT_LANG, RELATIVE_DAY_WORDS, WEEKDAY_WORDS, t

# TT-33 (UX round 2: a teammate's "on Monday" in their own words was not understood):
# a relative day or a weekday typed in words, in the three languages the bot
# speaks, whatever the person's language (the words live in app/bot/i18n/,
# RELATIVE_DAY_WORDS and WEEKDAY_WORDS). A relative day counts from today; a
# weekday is the next such day after today (today's own weekday = in seven
# days). An optional preposition may come first (DAY_PREFIXES).
_WEEKDAYS: dict[str, int] = {word: day for day, words in WEEKDAY_WORDS.items() for word in words}
# The apostrophe inside the Ukrainian word for Friday is typed three ways; the
# modifier letter (U+02BC) is the one the word list holds.
_APOSTROPHES = str.maketrans({"'": "ʼ", "’": "ʼ", "`": "ʼ"})


def parse_day_word(text: str, today: date) -> date | None:
    """A relative day or a weekday typed at the deadline step (TT-33), else None."""
    words = text.strip().rstrip(".!").casefold().translate(_APOSTROPHES).split()
    if len(words) == 2 and words[0] in DAY_PREFIXES:
        words = words[1:]
    if len(words) != 1:
        return None
    word = words[0]
    if word in RELATIVE_DAY_WORDS:
        return today + timedelta(days=RELATIVE_DAY_WORDS[word])
    if word in _WEEKDAYS:
        ahead = (_WEEKDAYS[word] - today.weekday()) % 7 or 7
        return today + timedelta(days=ahead)
    return None


_ISO_RE = re.compile(r"([0-9]{4})-([0-9]{2})-([0-9]{2})")
_FULL_RE = re.compile(r"([0-9]{1,2})\.([0-9]{1,2})\.([0-9]{4})")


# --- dates -------------------------------------------------------------------------


def _day(year: int, month: int, day: int) -> date | None:
    try:
        return date(year, month, day)
    except ValueError:
        return None


def parse_date_text(text: str, today: date) -> date | None:
    """A typed deadline, read the way the CLI reads `--deadline` (TT-13).

    `DD.MM.YYYY` and `YYYY-MM-DD` as written (a past day too: the caller asks
    about it). Day and month may have one digit in the dotted form. TT-33:
    also a relative day or a weekday in words, in any of the three languages
    (`parse_day_word`: "tomorrow", "on friday", and the uk / ru words of
    RELATIVE_DAY_WORDS and WEEKDAY_WORDS): its year is today's own, not a
    guess. None for anything else, impossible days (31.02) included, and for a
    day without its year (`DD.MM`, the team, 2026-12-22: the year is never
    guessed).
    """
    value = text.strip()
    if (day := parse_day_word(value, today)) is not None:
        return day
    if match := _ISO_RE.fullmatch(value):
        return _day(int(match[1]), int(match[2]), int(match[3]))
    if match := _FULL_RE.fullmatch(value):
        return _day(int(match[3]), int(match[2]), int(match[1]))
    return None


def european_date(value: str | None) -> str | None:
    """`2026-09-30` -> `30.09.2026` (the team's way, as the CLI prints it)."""
    if not value:
        return None
    try:
        day = date.fromisoformat(value)
    except ValueError:
        return value
    return f"{day:%d.%m.%Y}"


def show_date(value: str | None, lang: str = DEFAULT_LANG) -> str:
    """`2026-09-30` -> `30.09.2026 (Wed)` (the weekday in `lang`); nothing -> `none`."""
    shown = european_date(value)
    if shown is None or value is None:
        return t(lang, "wizard.no_date")
    try:
        weekday = date.fromisoformat(value).weekday()
    except ValueError:
        return shown
    return f"{shown} ({t(lang, f'weekday.{weekday}')})"
