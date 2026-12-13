"""Text a completion hands downstream (plan §7, §8.1).

* :func:`strip_refs` — an earlier report's body as the aggregator reads it in
  ``<prior_reports>``: no ``[n]`` marks (a reminder carries none, D4), no file
  chips ``[F3·S7]``, no embedded reference section.
* :func:`expander_body` over :func:`split_sides` — the data of each expander's
  ``<completion>`` section, one body per expander: ``<focus>`` (the chosen points' stored
  text), then ``<earlier_sub_queries>`` with only that expander's own side —
  the case expander's ``cases`` sub-queries, the reg expander's everything
  else — one line per graded sub-query::

      - G1 «لم يُجب» · WI-3 · الأنظمة: <the sub-query>
      - G2 «حُسم في WI-4» · WI-3 · الأنظمة: <the sub-query>
      - G3 «نُقلت مصادره» · WI-1 · الأنظمة: <the sub-query>

  group, its label (G2's names the card whose citations settled it), the
  sub-query's own report, its domain, its text on one line. The expander
  builders insert a body as it is (its tags are structure), so everything
  inside the tags is escaped here, as their ``_esc`` escapes a context block.
  The rules that say what each group means live with the expanders
  (``COMPLETION_RULES``).
"""
from __future__ import annotations

import html
import re
from collections.abc import Iterable

from shared.workspace.file_refs import strip_file_tags

from .models import EXPANDER_LINE_CAP, GradedSubQuery

GROUP_LABELS = {
    "G1": "لم يُجب",
    "G2": "حُسم في {alias}",
    "G3": "نُقلت مصادره",
}

DOMAIN_LABELS = {
    "regulations": "الأنظمة",
    "cases": "الأحكام",
    "compliance": "الخدمات الحكومية",
}

# A citation mark and the one space or tab before it: «… السداد [3]، …» →
# «… السداد، …». A reference number never reaches 1000, so a 4-digit bracket
# is a year («[1446]») and stays. A markdown link «[3](…)» stays.
_MARK_RE = re.compile(r"[ \t]?\[\s*\d{1,3}(?:\s*[,،]\s*\d{1,3})*\s*\](?!\()")

# A heading that is nothing but a reference-list title. The aggregator ships
# its references as rows, never in the body; this only guards older or edited
# text. Its section runs to the next heading or the end.
_REF_HEADING_RE = re.compile(
    r"^[ \t]*#{1,6}[ \t]*(?:قائمة[ \t]+)?(?:المراجع|المصادر)"
    r"(?:[ \t]+و(?:المراجع|المصادر))?[ \t]*:?[ \t]*$"
)
_HEADING_RE = re.compile(r"^[ \t]*#{1,6}[ \t]")


def _without_reference_sections(text: str) -> str:
    out: list[str] = []
    skipping = False
    for line in text.split("\n"):
        if _REF_HEADING_RE.match(line):
            skipping = True
            continue
        if skipping and _HEADING_RE.match(line):
            skipping = False
        if not skipping:
            out.append(line)
    return "\n".join(out)


def strip_refs(content_md: str | None) -> str:
    """``content_md`` without citation marks, file chips or a reference section."""
    text = str(content_md or "")
    if not text:
        return ""
    text = _without_reference_sections(text)
    text = strip_file_tags(text)
    text = _MARK_RE.sub("", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _esc(value: object) -> str:
    """As the expander prompts' ``_esc``: stored text never forges a tag."""
    return html.escape("" if value is None else str(value), quote=False)


#: The case expander writes ``cases`` sub-queries. Every other domain is the
#: reg expander's: prod's URAs carry ``regulations`` (``reg_search``) and
#: ``cases`` (``case_search``) only; ``compliance`` is the retired loop's.
CASE_DOMAINS = frozenset({"cases"})


def subquery_line(g: GradedSubQuery) -> str:
    label = GROUP_LABELS[g.group].format(alias=g.settled_in or g.report_alias)
    domain = DOMAIN_LABELS.get(g.domain, g.domain)
    # One line each.
    text = " ".join(g.text.split())
    return _esc(f"- {g.group} «{label}» · {g.report_alias} · {domain}: {text}")


def expander_body(
    focus_md: str | None,
    graded_in_order: Iterable[GradedSubQuery],
    *,
    cap: int = EXPANDER_LINE_CAP,
    recalled: Iterable[tuple[str, str, str]] = (),
) -> str | None:
    """``<focus>``, ``<earlier_sub_queries>`` (at most ``cap`` lines, in the
    order given), then ``<recalled_sources>`` — the earlier reports' sources this
    search already holds, in full: one ``<source from title>`` per
    ``(alias, title, text)`` (D24, D26). A source with no text keeps its title.
    A block with nothing in it is left out, and ``None`` when all are.

    ``focus_md`` (``open_points.render_focus``) comes unescaped by design: the
    block that carries a body escapes it."""
    parts: list[str] = []
    focus = (focus_md or "").strip()
    if focus:
        parts.append(f"<focus>\n{_esc(focus)}\n</focus>")
    lines = [subquery_line(g) for g in list(graded_in_order)[:max(0, cap)]]
    if lines:
        parts.append("<earlier_sub_queries>\n" + "\n".join(lines) + "\n</earlier_sub_queries>")
    held: list[str] = []
    for alias, title, text in recalled:
        title = " ".join(str(title or "").split())
        if not title and not str(text or "").strip():
            continue
        attrs = f'from="{_attr(alias)}" title="{_attr(title)}"'
        body = str(text or "").strip()
        held.append(f"<source {attrs}>\n{_esc(body)}\n</source>" if body else f"<source {attrs}/>")
    if held:
        parts.append("<recalled_sources>\n" + "\n".join(held) + "\n</recalled_sources>")
    return "\n".join(parts) if parts else None


def _attr(value: object) -> str:
    """``_esc`` for a double-quoted attribute value, on one line."""
    return _esc(" ".join(str(value or "").split())).replace('"', "&quot;")


def split_sides(
    graded_in_order: Iterable[GradedSubQuery],
) -> tuple[list[GradedSubQuery], list[GradedSubQuery]]:
    """``(reg side, case side)``, each in the order given."""
    graded = list(graded_in_order)
    return (
        [g for g in graded if g.domain not in CASE_DOMAINS],
        [g for g in graded if g.domain in CASE_DOMAINS],
    )


__all__ = [
    "CASE_DOMAINS",
    "DOMAIN_LABELS",
    "GROUP_LABELS",
    "expander_body",
    "split_sides",
    "strip_refs",
    "subquery_line",
]
