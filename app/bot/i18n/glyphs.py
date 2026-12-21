"""The glyphs that stand for the languages: the pig and the language buttons."""

from __future__ import annotations

from typing import Final

# What stands for the third language wherever it would be named: the pig, never
# a flag, never the word (owner, 2026-09-24).
PIG: Final = "\U0001f416"

# The language buttons: the dashboard switcher's glyphs. English and Ukrainian
# carry their own names too; the third is the pig alone, exactly as the dashboard
# switcher. They read the same in every language, so they are not in the dictionaries.
LANG_BUTTONS: Final[dict[str, str]] = {
    "en": "\U0001f1ec\U0001f1e7 English",  # the UK flag, as the dashboard's EN glyph
    "uk": "\U0001f1fa\U0001f1e6 Українська",  # the Ukrainian flag
    "ru": PIG,
}
