"""Every text the bot sends, in English, Ukrainian and Russian (TT-24).

Keys live in the code, sentences live here: `t(lang, key, **values)`. The
three dictionaries carry exactly the same keys with the same `{placeholders}`
(tests/test_bot_i18n.py checks it). The vocabulary follows the dashboard
(`app/static/i18n/`): status names, "My tasks", board and column words. The
voice is short and informal, Ukrainian and Russian on "ти" / "ты" (owner,
2026-09-24). No emojis in the texts; the only glyphs are the three language
buttons, the same as the dashboard switcher, and the pig (`PIG`). The third
language is never named in the product, in any language or spelling (owner,
2026-09-24 morning): its button, the "language set" confirmation and
`/whoami` show the pig alone (tests/test_language_name.py guards it).

Statuses are stored English and shown translated (`status_label`); a status the team
added (TT-38a) has one name, shown as typed in every language; dates stay
`DD.MM.YYYY`; board names are shown as stored.

Which language a person gets (`effective_lang`): the one they chose (the
language question at first contact, or `/language`), else the one derived
from Telegram's `language_code` (`uk` -> uk, `ru` -> ru, anything else ->
en), else English.

The package (TT-49): the dictionaries are `en.py`, `uk.py` and `ru.py`, the
pig and the language buttons `glyphs.py`; this module keeps the languages,
the menu, the deadline words and the lookup, and re-exports the rest.
"""

from __future__ import annotations

from typing import Final

from app import instance
from app.bot.i18n.en import EN
from app.bot.i18n.glyphs import LANG_BUTTONS, PIG
from app.bot.i18n.ru import RU
from app.bot.i18n.uk import UK

__all__ = [
    "DAY_PREFIXES",
    "DEFAULT_LANG",
    "DEFAULT_MENU_LANG",
    "EN",
    "LANGS",
    "LANG_BUTTONS",
    "MENU_COMMANDS",
    "MESSAGES",
    "PIG",
    "RELATIVE_DAY_WORDS",
    "RU",
    "UK",
    "WEEKDAY_WORDS",
    "bot_commands",
    "derive_lang",
    "effective_lang",
    "language_question",
    "normalize_lang",
    "status_label",
    "t",
]


LANGS: Final[tuple[str, ...]] = ("en", "uk", "ru")
DEFAULT_LANG: Final = "en"
# The "/" menu Telegram shows when no per-language or per-chat menu matches:
# English, like the bot's own fallback (coordinator, 2026-09-24; it was Russian
# from 2026-09-23 until TT-24 added the per-language menus).
DEFAULT_MENU_LANG: Final = "en"

# The "/" menu, alphabetical (owner 2026-09-23; `language` joined 2026-09-24, `name`
# 2026-09-25: TT-52, the name the team sees; `attach` 2026-09-26: TT-20c, a file for a task).
MENU_COMMANDS: Final[tuple[str, ...]] = (
    "agents",
    "attach",
    "language",
    "login",
    "name",
    "new",
    "notify_settings",
    "tasks",
    "token",
)


MESSAGES: Final[dict[str, dict[str, str]]] = {"en": EN, "uk": UK, "ru": RU}

# TT-33 (UX round 2: a teammate typed "в понедельник" at the deadline step): the words the `/new`
# wizard also reads a deadline from, in the three languages whatever the person's own
# (app/bot/wizard/dates.py `parse_day_word`). Lower case; the Ukrainian apostrophe is U+02BC.
# A relative day in days from today:
RELATIVE_DAY_WORDS: Final[dict[str, int]] = {
    "сьогодні": 0,
    "завтра": 1,
    "післязавтра": 2,
    "сегодня": 0,
    "послезавтра": 2,
    "today": 0,
    "tomorrow": 1,
}
# A weekday (Monday = 0), the nominative and the accusative, the short forms:
WEEKDAY_WORDS: Final[dict[int, tuple[str, ...]]] = {
    0: ("понеділок", "пн", "понедельник", "monday", "mon"),
    1: ("вівторок", "вт", "вторник", "tuesday", "tue"),
    2: ("середа", "середу", "ср", "среда", "среду", "wednesday", "wed"),
    3: ("четвер", "чт", "четверг", "thursday", "thu"),
    4: ("пʼятниця", "пʼятницю", "пт", "пятница", "пятницу", "friday", "fri"),
    5: ("субота", "суботу", "сб", "суббота", "субботу", "saturday", "sat"),
    6: ("неділя", "неділю", "нд", "воскресенье", "вс", "sunday", "sun"),
}
# The prepositions that may come first ("у пʼятницю", "во вторник", "on friday", "next monday"):
DAY_PREFIXES: Final[frozenset[str]] = frozenset({"в", "у", "на", "во", "on", "next"})


def normalize_lang(lang: str | None) -> str:
    """One of LANGS; anything else is English."""
    return lang if lang in MESSAGES else DEFAULT_LANG


def t(lang: str | None, key: str, /, **values: object) -> str:
    """The sentence `key` in `lang` (English for an unknown language), filled in.

    An unknown key raises KeyError: a typo must fail the tests, not reach a chat.
    `{app}` and `{team}` are the instance's words (TT-103, app/instance.py) unless given.
    """
    code = normalize_lang(lang)
    return MESSAGES[code][key].format(**{**instance.team_values(code), **values})


def derive_lang(language_code: str | None) -> str | None:
    """Telegram's `language_code` (an IETF tag: `uk`, `ru`, `en-US`) as one of LANGS:
    `uk` -> uk, `ru` -> ru, any other language -> en; None when Telegram sent none."""
    if not language_code:
        return None
    primary = language_code.strip().lower().replace("_", "-").split("-", 1)[0]
    return primary if primary in ("uk", "ru") else DEFAULT_LANG


def effective_lang(chosen: str | None, telegram_lang: str | None) -> str:
    """The person's choice, else what their Telegram says, else English."""
    if chosen in MESSAGES:
        return str(chosen)
    return derive_lang(telegram_lang) or DEFAULT_LANG


def status_label(lang: str | None, status: str) -> str:
    """A stored (English) status as the person reads it; an unknown value as it is (TT-38a:
    a status the team added reads as typed in every language)."""
    table = MESSAGES[normalize_lang(lang)]
    return table.get(f"status.{status}", status)


def language_question() -> str:
    """The first question: one line per language, in one message."""
    return "\n".join(MESSAGES[lang]["language.question"] for lang in LANGS)


def bot_commands(lang: str | None) -> list[dict[str, str]]:
    """The "/" menu (setMyCommands) in `lang`, alphabetical."""
    return [{"command": name, "description": t(lang, f"menu.{name}")} for name in MENU_COMMANDS]
