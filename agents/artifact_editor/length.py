"""length — count a document the way the user counts it.

Owner 2026-12-16 (``.claude/plans/editor_summarize.md`` D4): «٥٠٠٠ حرف» means
the characters of the text as the user copies it from the page — markdown
symbols gone, spaces included. Words are whitespace-separated tokens of that
same text.

Pure and dependency-free so the counting tool, the summarizer and the tests
share one definition.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

# ── Markdown → the text the user copies ──────────────────────────────────────

_COMMENT_RE = re.compile(r"<!--.*?-->", re.DOTALL)
_FENCE_RE = re.compile(r"^\s*(```|~~~).*$", re.MULTILINE)
_HR_RE = re.compile(r"^\s*([-*_])(\s*\1){2,}\s*$")
_TABLE_SEP_RE = re.compile(r"^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$")
_HEADING_RE = re.compile(r"^\s{0,3}#{1,6}\s+")
_QUOTE_RE = re.compile(r"^\s*(>\s?)+")
_BULLET_RE = re.compile(r"^\s*[-*+]\s+")
_IMAGE_RE = re.compile(r"!\[([^\]]*)\]\([^)]*\)")
_LINK_RE = re.compile(r"\[([^\]]+)\]\([^)]*\)")
_EMPHASIS_RE = re.compile(r"\*\*|__|~~|\*|`")
_SPACES_RE = re.compile(r"[ \t ‏‎]+")


def _plain_line(line: str) -> str:
    """One markdown line as it reads on the page (empty when it shows nothing)."""
    if _HR_RE.match(line) or _TABLE_SEP_RE.match(line):
        return ""
    line = _HEADING_RE.sub("", line)
    line = _QUOTE_RE.sub("", line)
    line = _BULLET_RE.sub("", line)
    stripped = line.strip()
    if stripped.startswith("|") or stripped.endswith("|"):
        # A table row: its cells read as words separated by a space.
        cells = [c.strip() for c in stripped.strip("|").split("|")]
        line = " ".join(c for c in cells if c)
    line = _IMAGE_RE.sub(r"\1", line)
    line = _LINK_RE.sub(r"\1", line)
    line = _EMPHASIS_RE.sub("", line)
    return _SPACES_RE.sub(" ", line).strip()


def plain_text(md: str) -> str:
    """The document as the user copies it: one line per paragraph or row."""
    if not md:
        return ""
    text = _COMMENT_RE.sub("", md)
    text = _FENCE_RE.sub("", text)
    lines = (_plain_line(ln) for ln in text.splitlines())
    return "\n".join(ln for ln in lines if ln)


# ── Measuring ────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Length:
    words: int
    chars: int             # with spaces (and one per line break) — D4
    chars_no_spaces: int


def measure(md: str) -> Length:
    plain = plain_text(md)
    return Length(
        words=len(plain.split()),
        chars=len(plain),
        chars_no_spaces=len(re.sub(r"\s", "", plain)),
    )


_SECTION_SPLIT_RE = re.compile(r"\n(?=\s{0,3}#{1,6}\s)")


def section_lengths(md: str) -> list[tuple[str, Length]]:
    """``(heading, length)`` per ``#`` section; text before the first heading
    is reported as «(قبل أول عنوان)»."""
    out: list[tuple[str, Length]] = []
    for part in _SECTION_SPLIT_RE.split(md or ""):
        if not part.strip():
            continue
        first = part.lstrip("\n").splitlines()[0]
        heading = _plain_line(first) if _HEADING_RE.match(first) else "(قبل أول عنوان)"
        out.append((heading[:80], measure(part)))
    return out


def _band(value: int, target: int, unit: str) -> str:
    low = int(target * 0.9)
    if value > target:
        over = value - target
        if over > target * 0.1:
            return (
                f"OVER the target of {target} {unit} by {over} — cut at least {over} "
                f"{unit}: delete whole sentences, repeated points and secondary "
                "detail; trimming single words will not get there."
            )
        return f"OVER the target of {target} {unit} by {over} — cut more."
    if value < low:
        return (
            f"UNDER the 90% band ({low}–{target} {unit}) by {low - value} — "
            "too short; restore substance (never past the target)."
        )
    return f"WITHIN the target band ({low}–{target} {unit})."


# Aim inside the band, not at its edge: a rewrite rarely lands exactly where
# it was planned.
AIM_FIX = 0.95
# The plan for a FIRST draft aims lower still: in the 2026-12-16 trials the
# model's first draft ran 45–125% over a character budget (4,750 planned →
# 7,010 written; 3,750 → 11,332). Models hold word and sentence counts far
# better than character counts, so budgets are given in words and sentences.
# 0.8 → 0.65 after the 50% trial (first draft 12,229 for an 8,413 target,
# i.e. ~1.45x its plan; then four whole rewrites of ~300 characters each).
AIM_PLAN = 0.65

_SENTENCE_RE = re.compile(r"[.!?؟؛\n]+")


def _sentences(text: str) -> int:
    return len([s for s in _SENTENCE_RE.split(text) if len(s.split()) >= 3])


def _budget_lines(md: str, value: int, target: int, unit: str, aim: float) -> list[str]:
    """Per-section budgets that bring ``md`` to ``aim`` × ``target``, in words
    and sentences (what a model can hold to) as well as the unit asked. The
    model plans badly by feel, so the arithmetic is done here."""
    goal = int(target * aim)
    factor = goal / value if value else 1.0
    total = measure(md)
    plain = plain_text(md)
    words_per_sentence = max(total.words / max(_sentences(plain), 1), 8.0)
    goal_words = round(total.words * factor)
    out = [
        f"Budget to land near {goal} {unit} ≈ {goal_words} words ≈ "
        f"{max(round(goal_words / words_per_sentence), 1)} sentences in all "
        f"(~{factor:.0%} of the present text). Per section — words "
        "(≈ sentences) — write each section to its word count:"
    ]
    for h, ln in section_lengths(md):
        w = max(round(ln.words * factor), 0)
        sentences = max(round(w / words_per_sentence), 1) if w else 0
        out.append(f"- {h}: {ln.words} words now → {w} words (≈ {sentences} sentences)")
    return out


def length_report(
    md: str,
    *,
    label: str = "the document",
    target_chars: int | None = None,
    target_words: int | None = None,
    sections: bool = True,
    aim: float = AIM_FIX,
) -> str:
    """The text the counting tools hand back to the model. Outside the target
    band, the per-section listing becomes a per-section budget toward
    ``aim`` × target."""
    total = measure(md)
    lines = [
        f"Length of {label}: {total.chars} characters (with spaces) · "
        f"{total.chars_no_spaces} characters (without spaces) · {total.words} words."
    ]
    budget: list[str] = []
    for target, value, unit in (
        (target_chars, total.chars, "characters"),
        (target_words, total.words, "words"),
    ):
        if not target:
            continue
        lines.append(_band(value, int(target), unit))
        if sections and not int(target * 0.9) <= value <= int(target):
            budget = _budget_lines(md, value, int(target), unit, aim)
    if budget:
        lines.extend(budget)
    elif sections:
        rows = section_lengths(md)
        if len(rows) > 1:
            lines.append("Per section (characters · words):")
            lines.extend(f"- {h}: {ln.chars} · {ln.words}" for h, ln in rows)
    return "\n".join(lines)


# ── Reading the target out of the request ────────────────────────────────────

_ARABIC_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")
_TARGET_RE = re.compile(
    r"(?<![\d.,٫٬])(\d+(?:[.,٫٬]\d+)*)\s*(الاف|آلاف|ألف|الف|k)?\s*"
    # the unit as a whole word: «حرفياً» / «حروفها» are not a count
    r"(حروف|حرفاً|حرفا|حرف|كلمات|كلمة|كلمه)(?![\u0621-\u064A])",
    re.IGNORECASE,
)
# Below these a number next to «حرف» / «كلمة» is not a summary size
# («نقل البند 3 حرفياً», «المادة 77 حرف…»).
MIN_TARGET_CHARS = 100
MIN_TARGET_WORDS = 10


def parse_target(text: str) -> tuple[int | None, int | None]:
    """``(target_chars, target_words)`` named in the request, else ``(None, None)``.

    «٥٠٠٠ حرف» / «5000 حرف» / «٥ آلاف كلمة» / «٥٠٠٠الاف حرف» (colloquial: the
    «الاف» after a full number adds nothing). The LAST length named wins: a
    correction («٥٠٠٠ كلمة … عفوا ٥٠٠٠ حرف») comes after what it corrects.
    """
    if not text:
        return None, None
    found: tuple[int | None, int | None] = (None, None)
    for m in _TARGET_RE.finditer(text.translate(_ARABIC_DIGITS)):
        raw = m.group(1)
        if m.group(2) and re.fullmatch(r"\d+[.٫]\d+", raw):
            n = round(float(raw.replace("٫", ".")) * 1000)  # «2.5 ألف»
        else:
            digits = re.sub(r"[,٬.٫]", "", raw)
            if not digits.isdigit():
                continue
            n = int(digits)
            if m.group(2) and n < 1000:
                n *= 1000
        chars = m.group(3).startswith("حر")
        if n < (MIN_TARGET_CHARS if chars else MIN_TARGET_WORDS):
            continue
        found = (n, None) if chars else (None, n)
    return found


# A share counts only when it is a share OF THE DOCUMENT («50% من حجمها»,
# «30% منها», «نصفها», «نص حجمها») — never a bare «15٪» (a tax rate) or
# «نصف المبلغ». Bare answers («٤٠٪»، «النص»، «الأولى») are the router's to map:
# it sees the question it asked.
_OF_DOC = r"(?:من\s*(?:ال)?(?:حجم|طول|أصل|اصل|نص|مستند|لائحة|مذكرة)|منها|منه)"
_PERCENT_RE = re.compile(
    r"(?<![\d.])(\d{1,2})\s*(?:%|٪|بال?م[اِ]?[ئي]ة|في\s*ال?م[اِ]?[ئي]ة)\s*" + _OF_DOC
)
_FRACTION_RE = re.compile(
    r"(?<![\u0621-\u064A])(?:ب|ال|بال|لل)?(ثلثي|ثلثين|نصف|نص|ثلث|ربع)"
    r"(?:(?:ها|ه)(?![\u0621-\u064A])|\s+(?:ال)?(?:حجم|طول))"
)
_FRACTIONS = {"ثلثي": 67, "ثلثين": 67, "نصف": 50, "نص": 50, "ثلث": 33, "ربع": 25}


def parse_percent(text: str) -> int | None:
    """The share of the document a request names («50% من حجمها»، «٣٠٪ منها»،
    «نصفها»، «نص حجمها»، «ثلثي الحجم»), else ``None``. Only 1–99.
    The LAST share named wins (a correction follows what it corrects)."""
    if not text:
        return None
    t = text.translate(_ARABIC_DIGITS)
    found: tuple[int, int] | None = None  # (position, value)
    for m in _PERCENT_RE.finditer(t):
        n = int(m.group(1))
        if 0 < n < 100:
            found = (m.start(), n)
    for m in _FRACTION_RE.finditer(t):
        if found is None or m.start() > found[0]:
            found = (m.start(), _FRACTIONS[m.group(1)])
    return found[1] if found else None


def describe_ar(before: Length, after: Length) -> str:
    """The before → after line the router repeats to the user (Latin digits)."""
    return (
        f"الطول قبل: {before.chars} حرفاً و{before.words} كلمة — "
        f"وبعد: {after.chars} حرفاً و{after.words} كلمة "
        "(الحروف محسوبة مع المسافات كما يُنسخ النص)."
    )


__all__ = [
    "Length",
    "plain_text",
    "measure",
    "section_lengths",
    "length_report",
    "describe_ar",
    "parse_target",
    "parse_percent",
]
