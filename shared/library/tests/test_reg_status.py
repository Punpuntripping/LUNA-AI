"""``shared.library.reg_status`` — the repeal vocabulary.

The whole point of this module is that it stays SILENT for everything except a
repeal. Most tests here assert an empty string, because a false «ملغي» on a law
still in force is the failure mode that would do the most damage.
"""
from __future__ import annotations

import pytest

from shared.library.reg_status import (
    REPEALED_LABEL_AR,
    is_repealed,
    status_line,
)


# Both live corpus spellings of the raw status map to the SAME status_class,
# which is exactly why nothing switches on status_raw (2026-08-24: «لاغي» 24
# rows, «ملغي» 4 rows).
@pytest.mark.parametrize("raw", ["ملغي", "لاغي", "", None])
def test_cancelled_is_repealed_whatever_the_raw_spelling(raw):
    assert is_repealed("cancelled") is True
    assert REPEALED_LABEL_AR in status_line("cancelled", raw)


# Every OTHER live status_class must render nothing at all — including the
# never-enacted consultation states, which are deliberately out of scope here.
@pytest.mark.parametrize(
    "status_class",
    [
        "in_force",
        "in_force_amended",
        "consultation_ended",
        "under_consultation",
        "in_progress",
    ],
)
def test_non_repealed_states_render_nothing(status_class):
    assert is_repealed(status_class) is False
    assert status_line(status_class, "أي نص") == ""


# An unknown / missing status must NOT be read as a repeal: inventing «ملغي»
# for a law that is merely unclassified is worse than staying silent.
@pytest.mark.parametrize("status_class", [None, "", "   ", "some_future_state"])
def test_unknown_status_never_claims_repeal(status_class):
    assert is_repealed(status_class) is False
    assert status_line(status_class, "ملغي") == ""


def test_raw_status_is_appended_when_it_adds_something():
    line = status_line("cancelled", "لاغي")
    assert line == f"{REPEALED_LABEL_AR} (النص الأصلي: لاغي)"


def test_raw_status_is_not_echoed_when_already_in_the_label():
    # «ملغي» is a substring of the label, so appending it would just stutter.
    assert status_line("cancelled", "ملغي") == REPEALED_LABEL_AR


def test_whitespace_is_tolerated():
    assert is_repealed("  cancelled  ") is True


# ---------------------------------------------------------------------------
# Drafts (owner 2026-12-15): a separate line, never folded into status_line,
# because the rerankers call status_line and must keep getting "" for a draft.
# ---------------------------------------------------------------------------

from shared.library.reg_status import (  # noqa: E402 — grouped with the draft tests
    DRAFT_CONSULTATION_LABEL_AR,
    DRAFT_IN_PROGRESS_LABEL_AR,
    DRAFT_STATUS_CLASSES,
    draft_line,
    draft_md_line,
    is_draft,
    is_draft_line,
    read_status_classes,
    status_note,
)


def test_the_consultation_label_is_the_owner_approved_wording():
    assert DRAFT_CONSULTATION_LABEL_AR == (
        "مسودة طرحت للاستطلاع العام — لم يتم التحقق من صدورها بصيغتها النهائية"
    )


def test_the_draft_classes_are_the_ones_migration_250_drops():
    assert DRAFT_STATUS_CLASSES == {"consultation_ended", "under_consultation", "in_progress"}


@pytest.mark.parametrize(
    "status_class, label",
    [
        ("consultation_ended", DRAFT_CONSULTATION_LABEL_AR),
        ("under_consultation", DRAFT_CONSULTATION_LABEL_AR),
        ("in_progress", DRAFT_IN_PROGRESS_LABEL_AR),
        (" consultation_ended ", DRAFT_CONSULTATION_LABEL_AR),
    ],
)
def test_a_draft_gets_its_line(status_class, label):
    assert is_draft(status_class) is True
    assert draft_line(status_class) == label
    assert draft_md_line(status_class) == f"**حالة النظام:** {label}"
    assert is_draft_line(draft_line(status_class)) is True
    # ...and the repeal-only line the rerankers read stays silent.
    assert status_line(status_class) == ""


@pytest.mark.parametrize(
    "status_class", ["in_force", "in_force_amended", "cancelled", None, "", "some_future_state"]
)
def test_nothing_else_is_a_draft(status_class):
    assert is_draft(status_class) is False
    assert draft_line(status_class) == ""
    assert draft_md_line(status_class) == ""


def test_status_note_is_repeal_first_then_draft():
    assert status_note("cancelled", "لاغي") == f"{REPEALED_LABEL_AR} (النص الأصلي: لاغي)"
    assert status_note("consultation_ended", "منتهي") == DRAFT_CONSULTATION_LABEL_AR
    assert status_note("in_force", "ساري") == ""
    assert status_note(None) == ""


def test_a_repeal_line_is_not_a_draft_line():
    assert is_draft_line(REPEALED_LABEL_AR) is False
    assert is_draft_line("ملغي — حلّ محله نظام آخر") is False
    assert is_draft_line("") is False and is_draft_line(None) is False


class _Query:
    def __init__(self, sb, table):
        self.sb, self.table, self.ids = sb, table, []

    def select(self, _cols):
        return self

    def in_(self, _col, ids):
        self.ids = list(ids)
        return self

    def execute(self):
        self.sb.calls.append(len(self.ids))
        if self.sb.fail:
            raise RuntimeError("db down")
        return type("R", (), {"data": [
            {"id": i, "status_class": self.sb.rows[i]} for i in self.ids if i in self.sb.rows
        ]})()


class _Supabase:
    def __init__(self, rows, fail=False):
        self.rows, self.fail, self.calls = rows, fail, []

    def table(self, name):
        assert name == "regulations_v2"
        return _Query(self, name)


def test_read_status_classes_batches_under_the_postgrest_cap():
    rows = {f"r{i}": ("consultation_ended" if i % 2 else "in_force") for i in range(450)}
    sb = _Supabase(rows)
    out = read_status_classes(sb, list(rows) + ["r1", "", None])
    assert out == rows
    assert sb.calls == [200, 200, 50]  # every read far under PostgREST's 1,000 rows


def test_read_status_classes_is_fail_soft():
    sb = _Supabase({"r1": "consultation_ended"}, fail=True)
    assert read_status_classes(sb, ["r1"]) == {}
    assert read_status_classes(sb, []) == {} and sb.calls == [1]
