"""Court points — favour rulings from the court the matter belongs to.

The corpus is lopsided: about 26 commercial rulings for every criminal one and
45 for every labour one (2026-12-13). Similarity alone therefore fills a labour
or criminal sub-query's window with commercial rulings. When the expander names
the court families the matter belongs to (``ExpanderOutputV2.courts``), every
ruling of those families gets points added to its similarity score BEFORE the
cut to the reranker's window — never after it, and never inside the reranker.

Owner rules (2026-12-13):
- the smaller a family's share of the corpus, the bigger its points;
- «ديوان المظالم — الدائرة الجزائية» counts as criminal AND administrative, and
  «ديوان المظالم — الدائرة التجارية» as commercial AND administrative;
- the Supreme Court and the Supreme Administrative Court get their own points,
  on top of any match points.

The numbers come from a replay of 261 production sub-queries (2026-12-13):
``min(0.08, 0.015 × ln(corpus ÷ family size))`` was the best of the formulas
tried, and 0.02 the largest supreme-court value that cost nothing. The points
change which courts the shown rulings come from; the reranker still decides
what is relevant. A ruling that matches two named families gets the larger
value once. With no family named, nothing is added and the order is untouched.

The raw ``score`` on a candidate is never changed — only the order and ``rank``.
"""
from __future__ import annotations

import math
from typing import TYPE_CHECKING, Callable, Iterable

if TYPE_CHECKING:
    from .models import ChannelCandidate

# Rulings in `cases`, and per family, counted on 2026-12-13. The formula is
# logarithmic, so the points move slowly: a family has to double in size to
# lose 0.01. Recount when a large ingest lands.
CORPUS_TOTAL = 37_935

MATCH_BETA = 0.015
MATCH_CAP = 0.08
SUPREME_POINTS = 0.02


def _has(*parts: str) -> Callable[[str], bool]:
    return lambda court: any(p in court for p in parts)


def _is(*names: str) -> Callable[[str], bool]:
    return lambda court: court in names


def _starts(*heads: str) -> Callable[[str], bool]:
    return lambda court: court.startswith(heads)


# Family name (what the expander outputs) → (rulings on 2026-12-13, does this
# `cases.court` text belong to it?). `cases.court` is free text with about 40
# distinct values; the tests check every one of them against this table.
COURT_FAMILIES: dict[str, tuple[int, Callable[[str], bool]]] = {
    "القضاء التجاري": (22_960, _has("التجاري")),
    "القضاء الإداري": (6_712, _has("ديوان المظالم")),
    "اللجان الضريبية والزكوية": (4_966, _starts("هيئة الزكاة والضريبة")),
    "لجان الأوراق المالية": (2_643, _has("الأوراق المالية")),
    "القضاء العام": (1_474, _is("العامة")),
    "القضاء الجنائي": (872, _has("الجزائية")),
    "القضاء العمالي": (509, _has("العمالية")),
    "لجان التأمين": (225, _has("التأمينية")),
    "لجان الملكية الفكرية": (124, _has("براءات الاختراع", "حقوق المؤلف")),
}

# «العليا» and «العليا -  الهيئة الدائمة» (the Supreme Court), and the three
# «المحكمة الإدارية العليا — …» texts. «الهيئة العليا لتسوية الخلافات العمالية»
# does not start with either and is not a supreme court.
_is_supreme = _starts("العليا", "المحكمة الإدارية العليا")

# The most families one search may name. A matter rarely sits in more than two.
MAX_COURTS = 2


def match_points(family: str) -> float:
    """Points for a ruling of ``family`` when that family is named; 0.0 if unknown."""
    entry = COURT_FAMILIES.get(family)
    if entry is None:
        return 0.0
    return min(MATCH_CAP, MATCH_BETA * math.log(CORPUS_TOTAL / entry[0]))


def clean_courts(values: object) -> list[str]:
    """Keep the known family names, in order, without repeats, at most ``MAX_COURTS``.

    Anything else the model wrote (an unknown name, a non-string, a bare string
    instead of a list) is dropped rather than failing the expander's output.
    """
    if isinstance(values, str):
        values = [values]
    if not isinstance(values, (list, tuple)):
        return []
    out: list[str] = []
    for v in values:
        name = v.strip() if isinstance(v, str) else ""
        if name in COURT_FAMILIES and name not in out:
            out.append(name)
    return out[:MAX_COURTS]


def court_points(court: str | None, courts: Iterable[str]) -> float:
    """Points one ruling gets for its ``court`` text, given the named families."""
    named = [f for f in courts if f in COURT_FAMILIES]
    if not named:
        return 0.0
    text = (court or "").strip()
    if not text:
        return 0.0
    points = max(
        (match_points(f) for f in named if COURT_FAMILIES[f][1](text)),
        default=0.0,
    )
    if _is_supreme(text):
        points += SUPREME_POINTS
    return points


def apply_court_points(
    candidates: list["ChannelCandidate"],
    courts: Iterable[str],
    *,
    top_n: int,
) -> tuple[list["ChannelCandidate"], int]:
    """Re-order one sub-query's rulings by ``score + points`` and renumber ``rank``.

    Returns ``(candidates, promoted)``: ``promoted`` is how many rulings are in
    the first ``top_n`` now that were not there before. The sort is stable, so
    rulings with equal totals keep their similarity order. With no named
    family, or nothing to move, the SAME list comes back untouched.
    """
    named = [f for f in courts if f in COURT_FAMILIES]
    if not named or not candidates:
        return candidates, 0
    ordered = sorted(
        candidates,
        key=lambda c: -(c.score + court_points((c.row or {}).get("court"), named)),
    )
    if all(a is b for a, b in zip(ordered, candidates)):
        return candidates, 0
    before = {c.case_id for c in candidates[:top_n]}
    promoted = sum(1 for c in ordered[:top_n] if c.case_id not in before)
    for i, c in enumerate(ordered, start=1):
        c.rank = i
    return ordered, promoted


def court_points_enabled() -> bool:
    """``CASE_COURT_POINTS_ENABLED`` — on unless the variable turns it off.

    Read per call; ``True`` when settings cannot load (bare test env), because
    the feature is inert anyway until an expander names a family.
    """
    try:
        from shared.config import get_settings

        return bool(getattr(get_settings(), "CASE_COURT_POINTS_ENABLED", True))
    except Exception:  # noqa: BLE001 — settings unavailable ⇒ default (on)
        return True
