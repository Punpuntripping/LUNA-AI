"""«البحث التكميلي» — a carried or recalled draft gets the draft line (owner 2026-12-15).

A URA stored before 2026-12-15 holds ``reg_status = ""`` for a draft, so the
status is read again (chunk → regulation → status_class, one batched read each)
instead of trusting the stored value.
"""
from __future__ import annotations

from _supp_fixtures import CONVO, USER, reg
from test_supplementary_bundle import _world

from agents.deep_search_v4.supplementary import build_bundle, inject_carried
from agents.deep_search_v4.supplementary.carry import refresh_draft_status
from agents.deep_search_v4.supplementary.recall import RecallRef, with_draft_line
from agents.deep_search_v4.ura.schema import RegURAResult, UnifiedRetrievalArtifact
from shared.library.reg_status import DRAFT_CONSULTATION_LABEL_AR, REPEALED_LABEL_AR

_DRAFT, _LAW, _GONE = "reg-draft", "reg-law", "reg-gone"
_LINE = f"**حالة النظام:** {DRAFT_CONSULTATION_LABEL_AR}"


def _with_corpus(supabase, chunk_regs: dict[str, str]):
    supabase.tables["chunks_v2"] = [{"id": c, "regulation_id": r} for c, r in chunk_regs.items()]
    supabase.tables["regulations_v2"] = [
        {"id": _DRAFT, "status_class": "consultation_ended"},
        {"id": _LAW, "status_class": "in_force"},
        {"id": _GONE, "status_class": "cancelled"},
    ]
    return supabase


def test_an_old_stored_draft_is_flagged_after_the_status_is_read_again():
    supabase = _with_corpus(_world(), {"a": _LAW, "b": _DRAFT, "c": _LAW, "e": _DRAFT})
    recalled = [
        RecallRef(id="WI-2·2", alias="WI-2", item_id="wi2", n=2, ref_id="reg:e", domain="regulations",
                  title="نظام تجريبي: المادة الخامسة", row=reg("e", sq=[1])),
        RecallRef(id="WI-1·1", alias="WI-1", item_id="wi1", n=1, ref_id="reg:a", domain="regulations",
                  title="نظام تجريبي: المادة الأولى", row=reg("a", "high", [0])),
    ]
    # The stored rows hold no status at all — as every URA before 2026-12-15 did.
    assert all(r.row["reg_status"] == "" for r in recalled)
    bundle = build_bundle(
        supabase, user_id=USER, conversation_id=CONVO, picked_item_ids=["wi2"], focus_md=None,
        recalled=recalled,
    )
    status = {c.ref_id: c.result.reg_status for c in bundle.carried}
    assert status == {
        "reg:e": DRAFT_CONSULTATION_LABEL_AR,  # recalled draft
        "reg:a": "",                          # recalled law in force
        "reg:b": DRAFT_CONSULTATION_LABEL_AR,  # carried draft
        "reg:c": "",                          # carried law in force
    }
    # One batched read per table, whatever the number of sources.
    assert len(supabase.filters_on("chunks_v2")) == 1
    assert len(supabase.filters_on("regulations_v2")) == 1

    # The expander reads the recalled draft under its line; the law in force is untouched.
    body = bundle.expander_body_reg_md
    held = body[body.index("<recalled_sources>"):].split("\n")
    assert held[1:4] == ['<source from="WI-2" title="نظام تجريبي: المادة الخامسة">', _LINE, ""]
    assert held[4] == "نص مادة تجريبية e"
    assert '<source from="WI-1" title="نظام تجريبي: المادة الأولى">\nنص مادة تجريبية a\n</source>' in body

    # Injected into the new search, the aggregator view carries it (→ <status>).
    ura = UnifiedRetrievalArtifact(high_results=[], medium_results=[])
    inject_carried(ura, bundle.carried)
    flagged = {r.ref_id: r.for_aggregator().reg_status for r in ura.high_results + ura.medium_results}
    assert flagged["reg:e"] == DRAFT_CONSULTATION_LABEL_AR and flagged["reg:a"] == ""


def _result(uid: str, status: str = "") -> RegURAResult:
    return RegURAResult(ref_id=f"reg:{uid}", source_type="chunk", relevance="medium", reg_status=status)


def test_a_stored_repeal_line_is_kept_and_a_new_draft_line_is_not_doubled():
    supabase = _with_corpus(_world(), {"x": _GONE, "y": _DRAFT})
    repealed = _result("x", REPEALED_LABEL_AR)
    already = _result("y", DRAFT_CONSULTATION_LABEL_AR)   # a URA stored after 2026-12-15
    drafts = refresh_draft_status(supabase, [repealed, already])
    assert repealed.reg_status == REPEALED_LABEL_AR
    assert already.reg_status == DRAFT_CONSULTATION_LABEL_AR
    assert drafts == {"reg:y": DRAFT_CONSULTATION_LABEL_AR}


def test_a_failed_read_changes_nothing_and_never_raises():
    supabase = _with_corpus(_world(fail={"chunks_v2"}), {"b": _DRAFT})
    result = _result("b")
    assert refresh_draft_status(supabase, [result]) == {}
    assert result.reg_status == ""
    assert refresh_draft_status(None, [result]) == {}


def test_with_draft_line():
    assert with_draft_line("نص", DRAFT_CONSULTATION_LABEL_AR) == f"{_LINE}\n\nنص"
    assert with_draft_line("نص", "") == "نص"
    assert with_draft_line("", DRAFT_CONSULTATION_LABEL_AR) == ""
