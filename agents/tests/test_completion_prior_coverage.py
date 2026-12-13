"""The analyzer's handoff on a «البحث التكميلي» turn (supplementary_search.md §9).

``completion=False`` (every turn today) must render the block byte for byte as
before. ``completion=True`` keeps "do not search for it again" for the
expanders and swaps "do not repeat it" for the reminder rule: the earlier
report reaches the aggregator in full, so a settled point is recalled by naming
its card, never answered again.
"""
from __future__ import annotations

import pytest

from agents.utils.prior_coverage import render_prior_coverage

HANDOFF = {
    "restatement": "عامل فُصل بتاريخ 2026/3/1 دون إخطار",
    "covered_quotes": [{"text": "مدة الإخطار ستون يوماً", "source_name": "نظام العمل"}],
    "missing": ["أثر الاتفاق المكتوب على المدة"],
}

# The header as it stood before the completion variant existed.
_HEADER_BEFORE = (
    "This turn continues an earlier search in this conversation. What follows is "
    "already established: take it as given, do not search for it again and do not "
    "repeat it. Work only on what is still needed, and keep every fact stated here."
)


@pytest.mark.parametrize("handoff", [HANDOFF, {}, {"missing": ["نقطة"]}])
def test_off_is_byte_identical(handoff):
    text = render_prior_coverage(handoff)
    assert render_prior_coverage(handoff, completion=False) == text
    assert text.startswith(_HEADER_BEFORE)
    if not handoff:
        assert text == _HEADER_BEFORE


def test_on_keeps_no_search_and_swaps_no_repeat_for_the_reminder():
    off = render_prior_coverage(HANDOFF)
    on = render_prior_coverage(HANDOFF, completion=True)
    head = on.split("\n\n")[0]
    assert "do not search for it again" in head
    assert "do not repeat it" not in head
    assert "names the earlier report's card" in head
    assert "WI-<n>" in head
    # Only the header changes: every fact below it is the same.
    assert on.split("\n\n")[1:] == off.split("\n\n")[1:]
    assert "«مدة الإخطار ستون يوماً» (نظام العمل)" in on
    assert "- أثر الاتفاق المكتوب على المدة" in on
