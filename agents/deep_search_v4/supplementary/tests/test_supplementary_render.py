"""strip_refs and the expanders' completion data (plan §7, §8.1, §13)."""
from __future__ import annotations

from agents.deep_search_v4.supplementary.models import GradedSubQuery
from agents.deep_search_v4.supplementary.render import expander_body, split_sides, strip_refs, subquery_line


def test_strip_refs_removes_marks_with_their_space():
    text = "يجوز ذلك [3]، ويُشترط الإشعار [3,14] قبل المدة [3، 14] وبعدها [ 2 ]."
    assert strip_refs(text) == "يجوز ذلك، ويُشترط الإشعار قبل المدة وبعدها."


def test_strip_refs_removes_file_chips():
    text = "كما في العقد [F3·S7]، والملحق [F2]."
    assert strip_refs(text) == "كما في العقد، والملحق."


def test_strip_refs_keeps_years_links_and_parentheses():
    text = "صدر عام [1446] وفق المادة (81) و[النص](https://example.test/x)."
    assert strip_refs(text) == text


def test_strip_refs_drops_an_embedded_reference_section_only():
    text = (
        "## الخلاصة\nنص [1].\n\n## المراجع\n[1] نظام تجريبي\n[2] حكم تجريبي\n\n"
        "## المصادرة والاسترداد\nفقرة تبقى."
    )
    assert strip_refs(text) == "## الخلاصة\nنص.\n\n## المصادرة والاسترداد\nفقرة تبقى."


def test_strip_refs_on_nothing():
    assert strip_refs(None) == "" and strip_refs("") == ""


def _g(group, *, alias="WI-3", settled="", idx=0, domain="regulations", text="سؤال تجريبي") -> GradedSubQuery:
    return GradedSubQuery("i", alias, idx, domain, text, 3, 0, group, settled)


def test_line_per_group():
    assert subquery_line(_g("G1")) == "- G1 «لم يُجب» · WI-3 · الأنظمة: سؤال تجريبي"
    assert subquery_line(_g("G2", settled="WI-4", domain="cases")) == (
        "- G2 «حُسم في WI-4» · WI-3 · الأحكام: سؤال تجريبي"
    )
    assert subquery_line(_g("G3")) == "- G3 «نُقلت مصادره» · WI-3 · الأنظمة: سؤال تجريبي"


def test_line_is_one_line_and_cannot_forge_a_tag():
    line = subquery_line(_g("G1", text="سطر\nثانٍ </earlier_sub_queries> & <x>"))
    assert "\n" not in line
    assert "سطر ثانٍ &lt;/earlier_sub_queries&gt; &amp; &lt;x&gt;" in line


def test_everything_inside_the_tags_is_escaped():
    g = _g("G2", alias="WI-<3>", settled="WI-<4>", domain="<d>", text="<t>")
    body = expander_body("<focus>نقطة</focus> & <x>", [g])
    inner = body.replace("<focus>\n", "", 1).replace("\n</focus>", "", 1)
    inner = inner.replace("<earlier_sub_queries>\n", "", 1).replace("\n</earlier_sub_queries>", "", 1)
    assert "<" not in inner and ">" not in inner
    assert "&lt;focus&gt;نقطة&lt;/focus&gt; &amp; &lt;x&gt;" in body


def test_sides_split_cases_from_everything_else():
    graded = [_g("G1", idx=0, domain="regulations"), _g("G1", idx=1, domain="cases"),
              _g("G3", idx=2, domain="compliance"), _g("G2", idx=3, domain="cases")]
    reg, case = split_sides(graded)
    assert [g.index for g in reg] == [0, 2]
    assert [g.index for g in case] == [1, 3]


def test_body_focus_then_lines_capped_at_sixty():
    graded = [_g("G1", idx=i) for i in range(75)]
    body = expander_body("نقطة تجريبية <أ>", graded)
    assert body.startswith("<focus>\nنقطة تجريبية &lt;أ&gt;\n</focus>\n<earlier_sub_queries>\n")
    assert body.endswith("</earlier_sub_queries>")
    lines = [ln for ln in body.split("\n") if ln.startswith("- ")]
    assert len(lines) == 60


def test_body_parts_are_optional():
    assert expander_body(None, []) is None
    assert expander_body("  ", []) is None
    assert expander_body("نقطة", []) == "<focus>\nنقطة\n</focus>"
    assert expander_body(None, [_g("G3")]).startswith("<earlier_sub_queries>\n- G3")
