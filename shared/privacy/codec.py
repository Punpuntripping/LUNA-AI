"""Reversible identifier-masking codec — PURE logic, no I/O, no network.

Part of the ``تقنيع المعرّفات`` (identifier masking / وضع السرية) feature.
Design source: ``.claude/plans/identifier_masking.md`` (Locked rules — implemented
here EXACTLY, not re-litigated) and memory ``project_pdpl_number_masking.md``.

The codec masks numeric identifiers (Saudi IDs, phones, IBANs, case numbers, …)
and email addresses in user text *before* it reaches an external LLM, and
restores the real values in anything the user sees. The per-user swap table
(real ↔ fake) lives in Postgres (see ``store.py``); this module is pure and only
manipulates in-memory mapping dicts injected by the caller. Newly-created fakes
are accumulated in ``PrivacyCodec.new_mappings`` for the wiring layer to persist.

--------------------------------------------------------------------------------
Detection pipeline (per "Locked rules"), all indices computed on the *normalized*
copy of the text (digit-normalization is 1:1 per char, so indices line up with
the original string — we detect on ``norm`` and splice replacements into the
ORIGINAL so untouched content stays byte-identical, including Arabic-Indic digits
inside excluded dates/money):

    NORMALIZE  Arabic-Indic (U+0660–0669) + Extended Arabic-Indic (U+06F0–06F9)
               digits → ASCII.  1:1, length-preserving.
    EMAILS     detected first; the whole address is swapped (own @ rule).
    DATES      (BEFORE dash-joining) 2–3 digit groups joined by a single
               consistent '/' or '-' where exactly one group is a 4-digit year
               (prefix 13|14 Hijri or 19|20 Gregorian) and every other group is
               1–2 digits with value 1..31  →  protected (untouched). The prefix
               test NEVER runs on unseparated runs (an ID can start 1446).
    MONEY      a money marker (مبلغ|ريال|ر.س|SAR|دولار) within a small window of
               the run  →  protected. (Comma-grouped amounts like 750,000 are
               inherently safe: commas split groups and are NOT join separators,
               so each grouped piece is <5 digits and never a candidate.)
    UNITS      (2026-12-22) every digit group stands on its own. Neighbouring
               groups are joined ONLY when together they are a recognised phone
               number or IBAN; "12500 8300 4700" is three figures, not one
               13-digit number. Invisible characters inside a number are ignored.
    AMOUNT     (2026-11-14) an 8–9 digit run ending in 000 (not a 9-digit
               phone), or written with two decimals ("12543750.50") → protected.
               Comma-grouped numbers are amounts by construction.
    COMPACT    (2026-12-22) an 8-digit group that is a valid date (20240512,
               14460915, 12052024) → protected.
    MASK       any run of ≥8 digits → keep first 5 digits, RANDOM digits for
               the rest, same length. Random per value (NOT a substitution
               cipher); the table remembers. Two exceptions to "random", so the
               model can still compare numbers: every written form of one phone
               shares a fake, and a number one digit away from a known one (an
               OCR slip) gets that number's fake with one digit changed. Runs of 5–7 digits are NOT masked
               any more (2026-11-14): they were overwhelmingly amounts, and the
               LLM re-formatted / computed on the fakes ("926,990 ريالاً").
               DECODE still handles ≥5-digit fakes minted under the old rule,
               and also matches comma-grouped fakes ("926,990").

--------------------------------------------------------------------------------
Ambiguities resolved (documented per task instruction):

1.  ENCODE is *position-preserving*: separators inside a run are kept and only
    the digit characters are substituted in place (a masked phone still looks
    like a phone to the LLM, and char-length is preserved). The stored
    ``fake_value`` is the UNSEPARATED concatenation of the substituted digits, so
    it matches however the LLM re-emits it. DECODE is position-preserving too
    (2026-12-22): the real digits go back into the separators as written.
2.  "Phones … collapse to consistent masking" (test cat. 2) is read as *same
    underlying value → same fake*, NOT as collapsing separators on encode.
3.  Date rule: non-year groups must be length 1–2 with integer value 1..31
    (covers both day ≤31 and month ≤12); separators within one date must be a
    single consistent character ('/' or '-').
4.  Money proximity window = 16 chars either side of the run. Markers matched as
    substrings; "SAR" matched case-insensitively.
5.  keep = 5 for every maskable run (length ≥ 8). (Pre-2026-11-14: 3 for 5–7,
    4 for ≥ 8 — legacy fakes in the table keep their old shape.)
6.  Groups can only be linked by dashes/spaces, never '/'. DECODE still tries a
    whole dash/space chain as one number, because fakes minted before 2026-12-22
    were joined that way.
7.  The damaged-fake tripwire may also fire on a real value that leaks into LLM
    output (a real shares its fake's kept prefix + length) or on a coincidental
    prefix collision. This is intentional: it is log-only in v1, carries only
    (kind, prefix, length) — never a value — and NEVER changes decode output
    (we never decode by prefix; two-clients-same-prefix is a swap hazard).
8.  Fake email domain is fixed to ``example.com`` (RFC 2606 reserved, neutral,
    non-identifying). The real domain is never kept.
9.  Residual (accepted 2026-12-22): an identifier split into short groups that is
    neither a phone nor an IBAN ("1023 456 789", "12-345678") is not masked, and
    neither is an 8-digit identifier that happens to be a valid compact date.
10. The pure fake-generation primitives live here (``generate_number_fake`` /
    ``generate_email_fake``); ``store.py`` reuses them to regenerate on a fake
    collision. Keeping them here preserves the "all pure logic in codec" split.
"""
from __future__ import annotations

import random
import re
from bisect import bisect_left
from collections.abc import Callable
from dataclasses import dataclass, field

# ---------------------------------------------------------------------------
# Digit normalization (Arabic-Indic + Extended Arabic-Indic → ASCII), 1:1
# ---------------------------------------------------------------------------

_ARABIC_INDIC = {0x0660 + i: str(i) for i in range(10)}        # ٠-٩
_EXT_ARABIC_INDIC = {0x06F0 + i: str(i) for i in range(10)}    # ۰-۹
_DIGIT_TRANSLATE: dict[int, str] = {**_ARABIC_INDIC, **_EXT_ARABIC_INDIC}

# Codepoint ranges for "is this char a digit in any supported script?"
_DIGIT_RANGES = (
    (0x0030, 0x0039),  # ASCII 0-9
    (0x0660, 0x0669),  # Arabic-Indic
    (0x06F0, 0x06F9),  # Extended Arabic-Indic
)


def normalize_digits(text: str) -> str:
    """Map Arabic-Indic and Extended Arabic-Indic digits to ASCII.

    1:1 per character (each digit → exactly one ASCII digit), so character
    indices are preserved between ``text`` and its normalized form. This is the
    property that lets us detect on the normalized copy and splice replacements
    into the original string.
    """
    return text.translate(_DIGIT_TRANSLATE)


def _is_digit_char(ch: str) -> bool:
    o = ord(ch)
    for lo, hi in _DIGIT_RANGES:
        if lo <= o <= hi:
            return True
    return False


# ---------------------------------------------------------------------------
# Public data classes
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class TripwireEvent:
    """A damaged-fake signal. Carries NO real/fake values — only shape.

    Emitted on decode when a run matches a known fake's kept prefix AND length
    but differs in the tail. Log-only in v1 (the codec returns these; Logfire
    emission happens in the wiring phase).
    """

    kind: str      # 'number' | 'email'
    prefix: str    # the kept prefix of the fake (first 3/4 digits) — shape only
    length: int    # length of the run


@dataclass
class DecodeResult:
    """Result of a decode pass."""

    text: str
    tripwires: list[TripwireEvent] = field(default_factory=list)
    restored_count: int = 0


@dataclass(frozen=True)
class AuditHit:
    """A leak candidate found by re-running detection on encoded text.

    Carries only shape info (kind + length), NEVER the value.
    """

    kind: str      # 'number' | 'email'
    length: int


@dataclass(frozen=True)
class NewMapping:
    """A newly-created real↔fake pair to be persisted by the wiring layer."""

    kind: str          # 'number' | 'email'
    real_value: str    # normalized ASCII form
    fake_value: str    # unseparated fake (digits) / fake email address


# ---------------------------------------------------------------------------
# Regexes / constants
# ---------------------------------------------------------------------------

# Digit group = maximal ASCII digit run (norm is already ASCII-normalized).
# Invisible characters (zero-width, bidi marks, soft hyphen) may sit inside a
# number: OCR and PDF text leave them there and no reader can see them.
_INVISIBLE = "\u00ad\u061c\u200b-\u200f\u202a-\u202e\u2060\u2066-\u2069\ufeff"
_DIGIT_GROUP_RE = re.compile(rf"[0-9](?:[{_INVISIBLE}]*[0-9])*")
_NON_DIGIT_RE = re.compile(r"[^0-9]+")

# Email address. Local part then @ then a dotted domain.
_EMAIL_RE = re.compile(
    r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9\-]+(?:\.[A-Za-z0-9\-]+)*\.[A-Za-z]{2,}"
)

# Date shape: 2 or 3 groups joined by a single, consistent '/' or '-'.
# Bounded by non-digits so we never grab part of a longer unseparated run.
_DATE_RE = re.compile(
    r"(?<![0-9])([0-9]{1,4})([/-])([0-9]{1,4})(?:\2([0-9]{1,4}))?(?![0-9])"
)

_YEAR_PREFIXES = frozenset({"13", "14", "19", "20"})

# Money markers. Arabic markers + case-sensitive/insensitive Latin ones.
_MONEY_MARKERS = ("مبلغ", "ريال", "ر.س", "دولار")
_MONEY_MARKERS_CI = ("sar",)
_MONEY_WINDOW = 16

# Chars that may link two digit groups: dashes, spaces, and what sits invisibly
# between them. Never a line break, a tab or '/'.
_JOIN_CHARS = frozenset(
    "- \u00a0\u202f\u2010\u2011\u2013"
    "\u00ad\u061c\u200b\u200c\u200d\u200e\u200f\u202a\u202b\u202c\u202d\u202e"
    "\u2060\u2066\u2067\u2068\u2069\ufeff"
)

# Encode floor: only runs of ≥8 digits are masked (owner decision 2026-11-14).
# Identifier classes (national ID / iqama, phones, 700 numbers, Najiz case
# numbers, IBAN/accounts) are ≥8 digits, while 5–7 digit runs were
# overwhelmingly amounts / quantities — masking those made the LLM compute on
# (and comma-format) fake amounts. Decode keeps the historical ≥5 floor so
# fakes minted under the old rule still decode.
_MASK_MIN_LEN = 8
_DECODE_MIN_LEN = 5

# Kept real prefix of a masked run (owner decision 2026-11-14: 5, was 3/4).
_KEEP_DIGITS = 5

# Round-amount rule ("ends in 000") applies only to 8–9 digit runs (10M–999M).
# ≥10 digits is identifier territory (ID / iqama / CR / 700 / case numbers are
# 10; IBANs and accounts longer) — one ending in 000 must still be masked.
_ROUND_AMOUNT_MAX_LEN = 9
# 9-digit local phone (5xxxxxxxx): vanity numbers ending 000 are common.
_PHONE9_RE = re.compile(r"^5[0-9]{8}$")

# A Saudi number as written, digits only: mobile or landline, local or with the
# country code (one stray 0 after the code is a common slip).
_SAUDI_PHONE_RE = re.compile(r"^(?:0|(?:00)?9660?)(?:5[0-9]{8}|1[1-7][0-9]{7})$")
# The same mobile in any of its forms; group 1 is the part that varies.
_MOBILE_RE = re.compile(r"^(|0|(?:00)?9660?)(5[0-9]{8})$")
_IBAN_PREFIX_RE = re.compile(rf"(?<![A-Za-z])SA[ {_INVISIBLE}]*$", re.IGNORECASE)
_IBAN_DIGITS = 22
# Decimals after a long number make it an amount: "12543750.50".
_DECIMALS_RE = re.compile(r"^[.٫][0-9]{2}(?![0-9]|[.٫/-][0-9])")
# Only the last digits of a number, quoted: «ينتهي بـ 0913», "****0913".
_PARTIAL_QUOTE_RE = re.compile(
    r"(?:(?:تنتهي|ينتهي|المنتهي|المنتهية|آخر|ending|last)[^0-9\n]{0,25}|[*•…]{2,} ?|[xX]{3,} ?)"
    r"([0-9]{4,6})(?![0-9])"
)
# A number longer than this is OCR noise, not something to compare digit by digit.
_NEAR_MAX_LEN = 34

# Space-grouped thousands, e.g. "150 000 000" (first group 1–3, rest exactly 3,
# no leading zero → never a phone like "055 123 4567").
_SPACE_THOUSANDS_RE = re.compile(r"^[1-9][0-9]{0,2}(?: [0-9]{3})+$")

# Comma-grouped number as an LLM writes it on output: "926,990" / "1٬250,000".
# Used by DECODE only (encode never sees these as runs — commas split groups).
_COMMA_GROUPED_RE = re.compile(r"(?<![0-9])[0-9]{1,3}(?:[,٬][0-9]{3})+(?![0-9])")

# Fast-reject pattern: any digit (any script) or an '@'. If absent, encode has
# nothing to do (used only when masking is ENABLED; the disabled path returns
# before touching any regex at all).
_HAS_WORK_RE = re.compile(r"[0-9٠-٩۰-۹@]")

_DIGITS = "0123456789"
_FAKE_EMAIL_DOMAIN = "example.com"
_EMAIL_LOCAL_ALPHA = "abcdefghijklmnopqrstuvwxyz"
_EMAIL_LOCAL_ALNUM = "abcdefghijklmnopqrstuvwxyz0123456789"


def _keep_len(length: int) -> int:
    """Digits to keep from the front: 5 for maskable runs (≥8).

    Shorter runs are never masked any more; 3 is kept only so the decode
    tripwire index still has a sane prefix for legacy 5–7 digit fakes.
    """
    return _KEEP_DIGITS if length >= _MASK_MIN_LEN else 3


# ---------------------------------------------------------------------------
# Fake generators (pure — injected RNG). Reused by store.py on collision retry.
# ---------------------------------------------------------------------------


def generate_number_fake(
    real_digits: str,
    rng: random.Random,
    avoid: set[str],
) -> str:
    """Random, keep-prefix, length-preserving fake for a digit run.

    Keeps the first ``_keep_len`` real digits; the tail is random. Guaranteed to
    differ from ``real_digits`` and to avoid every string in ``avoid`` (existing
    fakes). ``avoid`` should be the user's known fake set.
    """
    length = len(real_digits)
    keep = _keep_len(length)
    prefix = real_digits[:keep]
    n_rand = length - keep  # always ≥ 1 for length ≥ 5

    for _ in range(128):
        tail = "".join(rng.choice(_DIGITS) for _ in range(n_rand))
        fake = prefix + tail
        if fake != real_digits and fake not in avoid and not _reads_as_ordinary(fake):
            return fake

    # Deterministic fallback: walk the numeric space around the prefix.
    base = int(prefix + "0" * n_rand) if n_rand else int(prefix)
    span = 10 ** n_rand
    real_int = int(real_digits)
    for delta in range(span):
        candidate_int = base + delta
        fake = str(candidate_int).zfill(length)
        if len(fake) == length and fake != real_digits and fake not in avoid \
                and fake[:keep] == prefix and candidate_int != real_int:
            return fake
    raise ValueError("fake number space exhausted for run of length %d" % length)


def generate_email_fake(
    real_addr: str,
    rng: random.Random,
    avoid: set[str],
) -> str:
    """Random plausible local part + neutral fake domain. Never the real domain."""
    for _ in range(128):
        n = rng.randint(6, 12)
        first = rng.choice(_EMAIL_LOCAL_ALPHA)
        rest = "".join(rng.choice(_EMAIL_LOCAL_ALNUM) for _ in range(n - 1))
        fake = f"{first}{rest}@{_FAKE_EMAIL_DOMAIN}"
        if fake != real_addr and fake not in avoid:
            return fake
    # Fallback: deterministic suffix.
    i = 0
    while True:
        fake = f"user{i}@{_FAKE_EMAIL_DOMAIN}"
        if fake != real_addr and fake not in avoid:
            return fake
        i += 1


# ---------------------------------------------------------------------------
# Detection helpers (pure)
# ---------------------------------------------------------------------------


def _overlaps(span: tuple[int, int], spans: list[tuple[int, int]]) -> bool:
    s, e = span
    for a, b in spans:
        if s < b and a < e:
            return True
    return False


def _overlap_check(spans: list[tuple[int, int]]) -> Callable[[int, int], bool]:
    """:func:`_overlaps` for many questions over the same spans (which never
    overlap each other): a long document has thousands of both."""
    ordered = sorted(spans)
    starts = [s for s, _e in ordered]

    def check(s: int, e: int) -> bool:
        i = bisect_left(starts, e)
        return i > 0 and ordered[i - 1][1] > s

    return check


def _find_email_spans(norm: str) -> list[tuple[int, int, str]]:
    return [(m.start(), m.end(), m.group(0)) for m in _EMAIL_RE.finditer(norm)]


def _is_valid_date(groups: list[str]) -> bool:
    """Exactly one group is a valid 4-digit year; the rest are 1–2 digit 1..31."""
    year_count = 0
    others_ok = True
    for g in groups:
        if len(g) == 4 and g[:2] in _YEAR_PREFIXES:
            year_count += 1
            continue
        # non-year group: must be a plausible day/month
        if 1 <= len(g) <= 2 and 1 <= int(g) <= 31:
            continue
        others_ok = False
    return year_count == 1 and others_ok


def _find_date_spans(
    norm: str, email_spans: list[tuple[int, int]]
) -> list[tuple[int, int]]:
    spans: list[tuple[int, int]] = []
    for m in _DATE_RE.finditer(norm):
        groups = [g for g in (m.group(1), m.group(3), m.group(4)) if g is not None]
        if len(groups) < 2:
            continue
        if _overlaps((m.start(), m.end()), email_spans):
            continue
        if _is_valid_date(groups):
            spans.append((m.start(), m.end()))
    return spans


def _find_number_runs(
    norm: str, protected: list[tuple[int, int]]
) -> list[tuple[int, int, str]]:
    """Join digit groups separated ONLY by dash/space into runs.

    ``protected`` spans (dates, emails) act as barriers: groups inside them are
    dropped, and a run never joins across a protected region.
    Returns ``(start, end, digit_str)`` where ``digit_str`` is the run's digits
    with separators stripped and ``[start, end)`` is the full run span.
    """
    blocked = _overlap_check(protected)
    groups = [
        m.span() for m in _DIGIT_GROUP_RE.finditer(norm) if not blocked(*m.span())
    ]
    runs: list[tuple[int, int, str]] = []
    i = 0
    n = len(groups)
    while i < n:
        start, end = groups[i]
        j = i + 1
        while j < n:
            nxt_start, nxt_end = groups[j]
            gap = norm[end:nxt_start]
            if (
                gap
                and all(c in _JOIN_CHARS for c in gap)
                and not blocked(end, nxt_start)
            ):
                end = nxt_end
                j += 1
            else:
                break
        digit_str = _digits_of(norm[start:end])
        runs.append((start, end, digit_str))
        i = j
    return runs


def _runs_around_dates(norm: str) -> list[tuple[int, int, str]]:
    """Number runs as encode forms them: emails and dates are barriers."""
    emails = [(s, e) for (s, e, _a) in _find_email_spans(norm)]
    return _find_number_runs(norm, emails + _find_date_spans(norm, emails))


def _digits_of(span: str) -> str:
    return _NON_DIGIT_RE.sub("", span)


def _chains(
    norm: str, protected: list[tuple[int, int]]
) -> list[list[tuple[int, int, str]]]:
    """Digit groups ``(start, end, digits)``, listed with their dash/space neighbours."""
    chains: list[list[tuple[int, int, str]]] = []
    prev_end = -1
    blocked = _overlap_check(protected)
    for m in _DIGIT_GROUP_RE.finditer(norm):
        s, e = m.span()
        if blocked(s, e):
            prev_end = -1
            continue
        group = (s, e, _digits_of(m.group(0)))
        gap = norm[prev_end:s] if prev_end >= 0 else ""
        if gap and all(c in _JOIN_CHARS for c in gap):
            chains[-1].append(group)
        else:
            chains.append([group])
        prev_end = e
    return chains


def _iban_groups(norm: str, chain: list[tuple[int, int, str]], i: int) -> int:
    """How many groups from ``i`` make one Saudi IBAN (0 = none)."""
    if not _IBAN_PREFIX_RE.search(norm[max(0, chain[i][0] - 8):chain[i][0]]):
        return 0
    total = short = 0
    for n, (_s, _e, digits) in enumerate(chain[i:], start=1):
        total += len(digits)
        if total == _IBAN_DIGITS:
            return n
        if total > _IBAN_DIGITS + 2:
            break
        # OCR dropped or added a digit: still an IBAN, take what is there.
        if total >= _IBAN_DIGITS - 4:
            short = n
    return short


def _phone_groups(norm: str, chain: list[tuple[int, int, str]], i: int) -> int:
    """How many groups from ``i`` (two or more) make one phone number (0 = none)."""
    start, _end, first = chain[i]
    plus = start > 0 and norm[start - 1] == "+"
    if len(first) >= _MASK_MIN_LEN or i + 1 >= len(chain):
        return 0
    second = chain[i + 1][2]
    if not plus:
        # Without a '+', the written shape has to say "phone": a row of figures
        # or a spaced date can add up to the same digits.
        if first in ("966", "00966"):
            if not (second[0] in "51" and len(second) in (2, 3, 9)) and second[:2] != "05":
                return 0
        elif not (first[0] == "0" and (len(first) >= 3 or len(second) == 8)):
            return 0
    digits = first
    for n, (_s, end, more) in enumerate(chain[i + 1:], start=2):
        digits += more
        if len(digits) > 15:
            return 0
        if _SAUDI_PHONE_RE.match(digits):
            if not plus and _SPACE_THOUSANDS_RE.match(norm[start:end]):
                return 0
            return n
        if plus and not first.startswith("966") and len(first) <= 3 and len(digits) >= 11:
            return n
    return 0


def _units(
    norm: str, protected: list[tuple[int, int]]
) -> list[tuple[int, int, str]]:
    """Every number as ONE thing: a digit group, or the groups of a phone / IBAN."""
    units: list[tuple[int, int, str]] = []
    for chain in _chains(norm, protected):
        i = 0
        while i < len(chain):
            n = _iban_groups(norm, chain, i) or _phone_groups(norm, chain, i) or 1
            part = chain[i:i + n]
            units.append((part[0][0], part[-1][1], "".join(g[2] for g in part)))
            i += n
    return units


def _is_compact_date(digits: str) -> bool:
    """20240512 / 14460915 (year first) or 12052024 (day first)."""
    if len(digits) != 8:
        return False
    for year, month, day in (
        (digits[:4], digits[4:6], digits[6:]),
        (digits[4:], digits[2:4], digits[:2]),
    ):
        if year[:2] in _YEAR_PREFIXES and 1 <= int(month) <= 12 and 1 <= int(day) <= 31:
            return True
    return False


def _reads_as_ordinary(fake: str) -> bool:
    """A fake must not look like what encode leaves alone (a date, a round amount):
    a real one written in the text would then be "restored" to someone's number."""
    return _is_compact_date(fake) or (
        8 <= len(fake) <= _ROUND_AMOUNT_MAX_LEN and fake.endswith("000")
    )


def _canonical(digits: str) -> str:
    """One spelling for every form of a mobile number; anything else as it is."""
    m = _MOBILE_RE.match(digits)
    return "0" + m.group(2) if m else digits


def _in_form_of(written: str, canonical: str) -> str:
    """``canonical`` (a mobile, 05…) spelled the way ``written`` is spelled."""
    m = _MOBILE_RE.match(written)
    return m.group(1) + canonical[1:] if m else canonical


def _is_money_context(norm: str, start: int, end: int) -> bool:
    pre = norm[max(0, start - _MONEY_WINDOW):start]
    post = norm[end:end + _MONEY_WINDOW]
    ctx = pre + "\n" + post
    if any(marker in ctx for marker in _MONEY_MARKERS):
        return True
    low = ctx.lower()
    return any(marker in low for marker in _MONEY_MARKERS_CI)


def _looks_like_amount(norm: str, start: int, end: int, digits: str) -> bool:
    """Amount heuristics for a maskable run (money markers handled separately).

    * round: 8–9 digits ending in 000 (٠٠٠ normalizes to 000), not a 9-digit
      phone. ≥10 digits is never treated as round — identifier territory;
    * two decimals after it: "12543750.50" (same lengths);
    * space-grouped thousands: "150 000 000".
    (Comma-grouped amounts never reach here: commas split digit groups.)
    """
    if (
        len(digits) <= _ROUND_AMOUNT_MAX_LEN
        and digits.endswith("000")
        and not _PHONE9_RE.match(digits)
    ):
        return True
    if len(digits) <= _ROUND_AMOUNT_MAX_LEN and _DECIMALS_RE.match(norm[end:end + 6]):
        return True
    return bool(_SPACE_THOUSANDS_RE.match(norm[start:end]))


def _detect(
    norm: str,
) -> tuple[list[tuple[int, int, str]], list[tuple[int, int, str]]]:
    """Shared encode/audit detector.

    Returns ``(emails, candidates)`` where ``candidates`` are number runs of ≥8
    digits (see :func:`_units`) that are neither date-, money- nor amount-excluded. Both are expressed
    in ``norm`` coordinates (== original coordinates).
    """
    emails = _find_email_spans(norm)
    email_spans = [(s, e) for (s, e, _a) in emails]
    date_spans = _find_date_spans(norm, email_spans)
    protected = email_spans + date_spans

    candidates: list[tuple[int, int, str]] = []
    for (s, e, digits) in _units(norm, protected):
        if len(digits) < _MASK_MIN_LEN or _is_compact_date(digits):
            continue
        if _is_money_context(norm, s, e):
            continue
        if _looks_like_amount(norm, s, e, digits):
            continue
        candidates.append((s, e, digits))
    return emails, candidates


def _apply(text: str, repls: list[tuple[int, int, str]]) -> str:
    """Splice ``repls`` (non-overlapping) into ``text``."""
    if not repls:
        return text
    repls = sorted(repls, key=lambda r: r[0])
    out: list[str] = []
    cursor = 0
    for s, e, replacement in repls:
        if s < cursor:  # defensive: skip overlaps
            continue
        out.append(text[cursor:s])
        out.append(replacement)
        cursor = e
    out.append(text[cursor:])
    return "".join(out)


def _group_thousands(digits: str, sep: str) -> str:
    """'926543' → '926,543' (sep = ',' or '٬'). Leading zeros kept as-is."""
    head = len(digits) % 3 or 3
    parts = [digits[:head]] + [digits[i:i + 3] for i in range(head, len(digits), 3)]
    return sep.join(parts)


def _render_positional(original_span: str, fake_digits: str) -> str:
    """Place ``fake_digits`` onto the digit positions of ``original_span``.

    Non-digit chars (separators) are kept in place; each digit char (ASCII or
    Arabic-Indic) is replaced by the next fake digit (ASCII). Position-preserving
    → same char length, separators retained.
    """
    out: list[str] = []
    k = 0
    for ch in original_span:
        if _is_digit_char(ch):
            out.append(fake_digits[k])
            k += 1
        else:
            out.append(ch)
    return "".join(out)


# ---------------------------------------------------------------------------
# The codec
# ---------------------------------------------------------------------------


class PrivacyCodec:
    """Stateful per-user codec over an in-memory mapping.

    Construct with the user's existing mapping (loaded by ``store.py``). Fakes
    created during ``encode`` are appended to :attr:`new_mappings` for the wiring
    layer to persist. Pure: no I/O.
    """

    def __init__(
        self,
        real_to_fake: dict[str, str] | None = None,
        fake_to_real: dict[str, str] | None = None,
        *,
        rng: random.Random | None = None,
        enabled: bool = True,
    ) -> None:
        self.real_to_fake: dict[str, str] = dict(real_to_fake or {})
        self.fake_to_real: dict[str, str] = dict(fake_to_real or {})
        self.rng: random.Random = rng if rng is not None else random.SystemRandom()
        self.enabled = enabled
        self._new_mappings: list[NewMapping] = []
        # Index of (length, kept-prefix) over NUMBER fakes for the tripwire.
        self._number_fake_prefixes: set[tuple[int, str]] = set()
        # A mobile's canonical fake → its canonical real, for other written forms.
        self._mobile_fakes: dict[str, str] = {}
        for f, r in self.fake_to_real.items():
            self._index_fake(f)
            self._index_mobile(r, f)
        # Lookup for numbers one digit apart; built when the first fake is minted.
        self._near: dict[tuple[int, str], str] | None = None
        self._near_whole: dict[str, str] = {}

    # -- introspection -----------------------------------------------------

    @property
    def new_mappings(self) -> list[NewMapping]:
        """Fakes created since construction (to be persisted by the caller)."""
        return list(self._new_mappings)

    @property
    def fake_values(self) -> set[str]:
        """The user's known fake set (for :func:`audit`)."""
        return set(self.fake_to_real.keys())

    # -- internal bookkeeping ---------------------------------------------

    def _index_fake(self, fake: str) -> None:
        if "@" in fake:
            return
        length = len(fake)
        self._number_fake_prefixes.add((length, fake[:_keep_len(length)]))

    def _index_mobile(self, real: str, fake: str) -> None:
        if _MOBILE_RE.match(real) and _MOBILE_RE.match(fake):
            self._mobile_fakes.setdefault(_canonical(fake), _canonical(real))

    def _index_near(self, real: str) -> None:
        """Index ``real`` with each digit left out. The earliest number wins."""
        key = _canonical(real)
        if self._near is None or not _MASK_MIN_LEN <= len(key) <= _NEAR_MAX_LEN:
            return
        self._near_whole.setdefault(key, real)
        for i in range(len(key)):
            self._near.setdefault((i, key[:i] + key[i + 1:]), real)

    def _like_a_known_number(self, digits: str, avoid: set[str]) -> str | None:
        """A fake that differs from a known fake exactly where ``digits`` differs
        from the known real: the same phone in another form, or one digit
        changed, missing or added. ``None`` when nothing known is that close.

        The model can then see that two numbers may be one number misread, while
        each keeps its own row and restores exactly.
        """
        if len(digits) > _NEAR_MAX_LEN:
            return None
        if self._near is None:
            self._near = {}
            for known in self.real_to_fake:
                if "@" not in known:
                    self._index_near(known)
        new = _canonical(digits)
        real = self._near_whole.get(new)
        edit, at = "same", 0
        if real is None:
            for i in range(len(new)):
                real = self._near.get((i, new[:i] + new[i + 1:]))
                if real is not None:
                    edit, at = "changed", i
                    break
        if real is None:
            for i in range(len(new) + 1):
                real = self._near.get((i, new))
                if real is not None:
                    edit, at = "missing", i
                    break
        if real is None:
            for i in range(len(new)):
                real = self._near_whole.get(new[:i] + new[i + 1:])
                if real is not None:
                    edit, at = "added", i
                    break
        if real is None:
            return None

        like = _canonical(self.real_to_fake[real])
        if len(like) != len(_canonical(real)):
            return None
        if edit == "missing":
            like = like[:at] + like[at + 1:]
        elif edit == "added":
            like = like[:at] + new[at] + like[at:]
        options = [like]
        if edit in ("changed", "added"):
            if at < _KEEP_DIGITS:
                options = [like[:at] + new[at] + like[at + 1:]]
            else:
                taken = like[at] if edit == "changed" else ""
                spare = [d for d in _DIGITS if d != taken]
                self.rng.shuffle(spare)
                options = [like[:at] + d + like[at + 1:] for d in spare]
        for option in options:
            fake = _in_form_of(digits, option)
            if (
                len(fake) == len(digits)
                and fake != digits
                and fake not in avoid
                and not _reads_as_ordinary(fake)
            ):
                return fake
        return None

    def _record(self, kind: str, real: str, fake: str) -> None:
        self.real_to_fake[real] = fake
        self.fake_to_real[fake] = real
        self._index_fake(fake)
        if kind == "number":
            self._index_mobile(real, fake)
            self._index_near(real)
        self._new_mappings.append(NewMapping(kind, real, fake))

    def _fake_for_number(self, digits: str) -> str | None:
        """Fake for a number run, or ``None`` if it should be left untouched.

        Idempotence: a run that is already a known fake is left as-is.
        """
        if digits in self.fake_to_real:      # already a fake → leave untouched
            return None
        existing = self.real_to_fake.get(digits)
        if existing is not None:
            return existing
        if self._real_number(digits) is not None:
            return None                      # a known mobile fake in another form
        avoid = self.fake_to_real.keys() | self.real_to_fake.keys()
        fake = self._like_a_known_number(digits, avoid)
        if fake is None:
            # A mobile is always minted from its local form, so that every form
            # keeps the same digits.
            canonical = generate_number_fake(_canonical(digits), self.rng, avoid)
            fake = _in_form_of(digits, canonical)
            if fake in avoid:
                fake = generate_number_fake(digits, self.rng, avoid)
        self._record("number", digits, fake)
        return fake

    def _fake_for_email(self, addr: str) -> str | None:
        if addr in self.fake_to_real:        # already a fake → leave untouched
            return None
        existing = self.real_to_fake.get(addr)
        if existing is not None:
            return existing
        fake = generate_email_fake(addr, self.rng, set(self.fake_to_real.keys()))
        self._record("email", addr, fake)
        return fake

    # -- encode ------------------------------------------------------------

    def encode(self, text: str) -> str:
        """Mask identifiers + emails. Byte-identical no-op when disabled.

        Position-preserving: separators inside a masked run are retained and only
        digit characters are substituted; the stored fake is the unseparated
        digit concatenation.
        """
        if not self.enabled:
            return text  # passthrough: zero regex work
        if not _HAS_WORK_RE.search(text):
            return text
        norm = normalize_digits(text)
        emails, candidates = _detect(norm)
        if not emails and not candidates:
            return text

        repls: list[tuple[int, int, str]] = []
        for (s, e, addr) in emails:
            fake = self._fake_for_email(addr)
            if fake is not None:
                repls.append((s, e, fake))
        known = [
            (s, e) for (s, e, _r) in self._find_fakes(norm, [(s, e) for (s, e, _a) in emails])
        ] if candidates else []
        is_known = _overlap_check(known)
        for (s, e, digits) in candidates:
            if is_known(s, e):
                continue
            fake = self._fake_for_number(digits)
            if fake is not None:
                repls.append((s, e, _render_positional(text[s:e], fake)))
        return _apply(text, repls)

    # -- decode ------------------------------------------------------------

    def decode(self, text: str) -> DecodeResult:
        """Restore real values. ALWAYS active (never gated by ``enabled``).

        Applies NO date/money exclusions — exact membership in the fake table is
        the sole decode criterion (:meth:`_find_fakes`). The real digits go back
        into the separators as written. A run that matches a known fake's kept
        prefix + length but differs in the tail raises a tripwire (never decoded
        by prefix).
        """
        norm = normalize_digits(text)
        repls: list[tuple[int, int, str]] = []
        tripwires: list[TripwireEvent] = []
        restored = 0

        # Emails first (exact match only; no prefix tripwire for emails).
        email_spans_raw = _find_email_spans(norm)
        for (s, e, addr) in email_spans_raw:
            real = self.fake_to_real.get(addr)
            if real is not None and "@" in real:
                repls.append((s, e, real))
                restored += 1

        email_spans = [(s, e) for (s, e, _a) in email_spans_raw]

        # Comma-grouped fakes: the LLM often re-formats a fake as "926,990".
        # Exact match on the separator-stripped digits only; the real value is
        # re-grouped with the same separator so the output keeps its format.
        decoded_spans: list[tuple[int, int]] = []
        for m in _COMMA_GROUPED_RE.finditer(norm):
            if _overlaps((m.start(), m.end()), email_spans):
                continue
            sep = "٬" if "٬" in m.group(0) else ","
            digits = re.sub(r"[,٬]", "", m.group(0))
            if len(digits) < _DECODE_MIN_LEN:
                continue
            real = self.fake_to_real.get(digits)
            if real is not None and "@" not in real:
                repls.append((m.start(), m.end(), _group_thousands(real, sep)))
                decoded_spans.append((m.start(), m.end()))
                restored += 1

        # Numbers: exact membership in the table, whatever is written around them.
        blocked = email_spans + decoded_spans
        found = self._find_fakes(norm, blocked)
        for (s, e, real) in found:
            repls.append((s, e, _render_positional(text[s:e], real)))
            restored += 1

        is_hit = _overlap_check([(s, e) for (s, e, _r) in found])
        for (s, e, digits) in _find_number_runs(norm, blocked):
            if is_hit(s, e):
                continue
            tw = self._tripwire_for_number(digits)
            if tw is not None:
                tripwires.append(tw)

        return DecodeResult(_apply(text, repls), tripwires, restored)

    def _find_fakes(
        self, norm: str, blocked: list[tuple[int, int]]
    ) -> list[tuple[int, int, str]]:
        """Every known fake in ``norm`` as ``(start, end, real digits)``.

        A whole dash/space chain first, then what is left of it without its dates
        (encode never joined across one), then any neighbouring groups inside it,
        longest first. A part of a chain needs 8+ digits: the short fakes minted
        before 2026-11-14 look like ordinary figures, and a row of figures must
        not be "restored".
        """
        if not self.fake_to_real:
            return []
        found: list[tuple[int, int, str]] = []

        def take(s: int, e: int, digits: str) -> bool:
            real = self._real_number(digits)
            if real is None or len(real) != len(digits):
                return False
            found.append((s, e, real))
            return True

        beside_dates: list[tuple[int, int, str]] | None = None
        for chain in _chains(norm, blocked):
            s, e = chain[0][0], chain[-1][1]
            digits = "".join(g[2] for g in chain)
            if len(digits) < _DECODE_MIN_LEN or take(s, e, digits):
                continue
            if beside_dates is None:
                beside_dates = _runs_around_dates(norm)
                run_starts = [a for (a, _b, _d) in beside_dates]
            near = beside_dates[bisect_left(run_starts, s):bisect_left(run_starts, e)]
            taken = [
                (a, b)
                for (a, b, part) in near
                if b <= e and len(part) >= _DECODE_MIN_LEN and take(a, b, part)
            ]
            i = 0
            while i < len(chain):
                step = 1
                for j in range(min(len(chain), i + 12), i, -1):
                    part = chain[i:j]
                    joined = "".join(g[2] for g in part)
                    if len(joined) < _MASK_MIN_LEN:
                        break
                    span = (part[0][0], part[-1][1])
                    if not _overlaps(span, taken) and take(*span, joined):
                        step = j - i
                        break
                i += step
        return found

    def _real_number(self, digits: str) -> str | None:
        real = self.fake_to_real.get(digits)
        if real is not None:
            return real if "@" not in real else None
        if digits in self.real_to_fake or not _MOBILE_RE.match(digits):
            return None
        canonical = self._mobile_fakes.get(_canonical(digits))
        return _in_form_of(digits, canonical) if canonical is not None else None

    def leaves_fake(self, text: str, source: str = "") -> bool:
        """Whether a fake would survive :meth:`decode` of ``text``, whole or damaged.

        For a write that must store real text. ``source`` is the encoded text the
        model read. A true result refuses the write, and a false refusal of an
        ordinary figure is worse than the bug, so only what ties to this table
        counts:

        * an exact fake that did not decode, with other digits joined to it;
        * a group of a fake that encode masked across separators, written apart
          from the rest of that fake, so no part of it decodes. Only groups of 5+
          digits: shorter ones are ordinary numbers;
        * a fake's length and kept prefix with another tail, which is the
          tripwire. Not in a money context, where encode masks nothing, and not a
          number the model read unmasked, which it copied;
        * an address at the fake domain that is no known value.

        A known real value is never refused: it shares its fake's kept prefix and
        length. Not caught: a fake with a digit added or dropped, or a changed
        kept prefix. Commas written into a fake are decoded, so they do not count.
        """
        norm = normalize_digits(self.decode(text).text)
        for (_s, _e, addr) in _find_email_spans(norm):
            if addr.endswith(f"@{_FAKE_EMAIL_DOMAIN}") and addr not in self.real_to_fake:
                return True

        read = normalize_digits(source)
        unmasked: set[str] = set()
        pieces: set[str] = set()
        masked = self._find_fakes(read, [])
        for (s, e, _real) in masked:
            groups = [_digits_of(g) for g in _DIGIT_GROUP_RE.findall(read[s:e])]
            if len(groups) > 1:
                pieces.update(g for g in groups if len(g) >= 5)
        masked_spans = [(s, e) for (s, e, _real) in masked]
        for chain in _chains(read, masked_spans):
            unmasked.update(g[2] for g in chain)
            unmasked.add("".join(g[2] for g in chain))

        emails = [(s, e) for (s, e, _a) in _find_email_spans(norm)]
        for (s, e, digits) in _units(norm, emails + _find_date_spans(norm, emails)):
            if digits in self.real_to_fake:
                continue
            if digits in self.fake_to_real or digits in pieces:
                return True
            if (
                digits not in unmasked
                and not _is_compact_date(digits)
                and not _is_money_context(norm, s, e)
                and self._tripwire_for_number(digits) is not None
            ):
                return True
        return False

    def _tripwire_for_number(self, digits: str) -> TripwireEvent | None:
        if digits in self.fake_to_real:  # exact fake → not a tripwire (decoded)
            return None
        length = len(digits)
        prefix = digits[:_keep_len(length)]
        if (length, prefix) in self._number_fake_prefixes:
            return TripwireEvent("number", prefix, length)
        return None

    # -- checks on text at the edges (counts only, never values) -----------

    def known_reals_in(self, text: str) -> int:
        """How many of this user's own real values stand unmasked in ``text``.

        For text a model was sent. Counts only what encode would have masked, so
        amounts, dates and numbers beside a money word do not count.
        """
        if not self.enabled or not self.real_to_fake or not _HAS_WORK_RE.search(text):
            return 0
        emails, candidates = _detect(normalize_digits(text))
        values = [addr for (_s, _e, addr) in emails] + [d for (_s, _e, d) in candidates]
        return sum(1 for v in values if v in self.real_to_fake and v not in self.fake_to_real)

    def partial_quotes_in(self, text: str) -> int:
        """How many times ``text`` quotes only the END of a fake ("ending in 0913",
        "****0913"). It cannot be restored: the digits alone name no number."""
        if not self.fake_to_real or not _HAS_WORK_RE.search(text):
            return 0
        count = 0
        for m in _PARTIAL_QUOTE_RE.finditer(normalize_digits(text)):
            tail = m.group(1)
            if any(
                fake.endswith(tail) and not real.endswith(tail)
                for fake, real in self.fake_to_real.items()
            ):
                count += 1
        return count

    # -- audit (detector-as-auditor, Layer 4) -----------------------------

    def audit(self, text: str) -> list[AuditHit]:
        """Convenience: :func:`audit` against this codec's own fake set."""
        return audit(text, self.fake_values)


# ---------------------------------------------------------------------------
# Module-level convenience API
# ---------------------------------------------------------------------------


def encode(text: str, codec: PrivacyCodec) -> str:
    """Mask ``text`` using ``codec`` (see :meth:`PrivacyCodec.encode`)."""
    return codec.encode(text)


def decode(text: str, codec: PrivacyCodec) -> DecodeResult:
    """Restore ``text`` using ``codec`` (see :meth:`PrivacyCodec.decode`)."""
    return codec.decode(text)


def audit(text: str, known_fakes: set[str]) -> list[AuditHit]:
    """Re-run the encode detector on (already-encoded) ``text``.

    Any candidate whose value is NOT a known fake is a leak candidate. Returns
    shape-only hits (kind + length), never values. Excluded dates/money are not
    candidates, so a correctly-encoded text yields ``[]``.
    """
    norm = normalize_digits(text)
    emails, candidates = _detect(norm)
    hits: list[AuditHit] = []
    for (_s, _e, addr) in emails:
        if addr not in known_fakes:
            hits.append(AuditHit("email", len(addr)))
    for (_s, _e, digits) in candidates:
        if digits not in known_fakes:
            hits.append(AuditHit("number", len(digits)))
    return hits
