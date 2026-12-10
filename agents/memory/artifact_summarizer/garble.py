"""A mechanical check for text extracted with every word's letters reversed.

Why (owner 2026-12-10, convo 71f57f5c): a court PDF read from its stored text
layer (the OCR allowance had run out) came out as «ةدالما نم (2) مقر» for «المادة
(2) رقم», mixed with control characters. The summarizer model reads such text back
well enough to summarise it as a clean judgment, so the ``corrupted`` label never
came from the prompt alone. This check decides it instead and tells the model.

The signal: «ة» and «ى» only ever END an Arabic word. Reversed, they START words.
``starts / (starts + ends)`` is about 0 in real text and about 0.9 in reversed text.

Measured 2026-12-10 over the ~1,030 live attachments with text:
- every file at or above 0.2 was read from a PDF text layer, and no OCR'd file was;
- the 13 at or above 0.8 were reversed throughout: reversed «من/في/على»
  outnumbered the real ones about 10 to 1, with hundreds of control characters;
- 0.5–0.8 were partly reversed (some pages readable). Those are not ``corrupted``:
  the model labels them and says which part is garbled.
"""
from __future__ import annotations

import re

#: The Arabic letters ء…ي (tatweel included). Diacritics are outside: «ةً» ends a word.
_LETTERS = "ء-ي"
_STARTS = re.compile(rf"(?<![{_LETTERS}])[ةى]")
_ENDS = re.compile(rf"[ةى](?![{_LETTERS}])")

#: Fully reversed: at least this share of the «ة/ى» words start with the letter.
REVERSED_SHARE_MIN = 0.8
#: Fewer «ة/ى» words than this say nothing either way (a short or non-Arabic file).
MIN_SIGNALS = 30


def reversed_share(text: str | None) -> tuple[float, int]:
    """``(share, signals)``: the share of «ة/ى» words that START with the letter,
    and how many such words were seen."""
    text = text or ""
    starts = len(_STARTS.findall(text))
    ends = len(_ENDS.findall(text))
    seen = starts + ends
    return (starts / seen if seen else 0.0), seen


def reads_reversed(text: str | None) -> bool:
    """The text's words are reversed throughout: nothing in it can be relied on."""
    share, seen = reversed_share(text)
    return seen >= MIN_SIGNALS and share >= REVERSED_SHARE_MIN


def extraction_check_block(text: str | None) -> str:
    """The ``<extraction_check>`` block of the summarizer's input, or ``""`` when the
    text is not reversed throughout (the input then stays as it was)."""
    if not reads_reversed(text):
        return ""
    share, _seen = reversed_share(text)
    return (
        "<extraction_check>\n"
        f"A mechanical check of content_md: {round(share * 100)}% of the words that "
        "should END with «ة» or «ى» START with it instead. Each word's letters are "
        "reversed throughout, as a broken PDF text layer yields. This file is "
        "`corrupted`: follow «A `corrupted` file», even where you can read the words "
        "back.\n"
        "</extraction_check>"
    )


__all__ = [
    "MIN_SIGNALS",
    "REVERSED_SHARE_MIN",
    "extraction_check_block",
    "reads_reversed",
    "reversed_share",
]
