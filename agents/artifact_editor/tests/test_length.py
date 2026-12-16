"""The editor's counting rules (editor_summarize.md D4): «حرف» = characters of
the text as the user copies it from the page, spaces included."""
from __future__ import annotations

import pytest

from agents.artifact_editor.length import (
    describe_ar,
    length_report,
    measure,
    parse_percent,
    plain_text,
    section_lengths,
)

DOC = (
    "# مذكرة جوابية\n\n"
    "## بيانات القضية\n"
    "| البيان | التفصيل |\n"
    "| --- | --- |\n"
    "| المحكمة | المحكمة العامة بمكة |\n\n"
    "## أولاً: الدفع بسابقة الأوان\n"
    "**نتمسك** بعدم قبول الدعوى *لسابقة* أوانها [المادة 3](http://x).\n\n"
    "- بند أول\n"
    "1. بند مرقم\n\n"
    "---\n"
    "> اقتباس من الإقرار\n"
    "<!-- ملاحظة للكاتب -->\n"
)


def test_markdown_symbols_do_not_count():
    assert plain_text(DOC) == (
        "مذكرة جوابية\n"
        "بيانات القضية\n"
        "البيان التفصيل\n"
        "المحكمة المحكمة العامة بمكة\n"
        "أولاً: الدفع بسابقة الأوان\n"
        "نتمسك بعدم قبول الدعوى لسابقة أوانها المادة 3.\n"
        "بند أول\n"
        "1. بند مرقم\n"
        "اقتباس من الإقرار"
    )


def test_chars_include_spaces_and_words_split_on_whitespace():
    plain = plain_text(DOC)
    m = measure(DOC)
    assert m.chars == len(plain)
    assert m.chars_no_spaces == len("".join(plain.split()))
    assert m.words == len(plain.split())
    assert m.chars > m.chars_no_spaces


def test_spaces_inside_a_line_collapse_and_blank_lines_vanish():
    assert measure("نص   مع\t\tمسافات\n\n\n\nسطر").chars == len("نص مع مسافات\nسطر")


def test_diacritics_are_characters():
    assert measure("مُذكِّرة").chars == len("مُذكِّرة")


def test_empty_document():
    m = measure("")
    assert (m.words, m.chars, m.chars_no_spaces) == (0, 0, 0)


def test_sections_are_reported_per_heading():
    rows = section_lengths(DOC)
    assert [h for h, _ in rows] == [
        "مذكرة جوابية",
        "بيانات القضية",
        "أولاً: الدفع بسابقة الأوان",
    ]
    assert sum(ln.words for _, ln in rows) == measure(DOC).words


def test_text_before_the_first_heading_is_its_own_section():
    rows = section_lengths("مقدمة بلا عنوان\n## القسم\nنص")
    assert rows[0][0] == "(قبل أول عنوان)"


def test_report_says_over_under_within_the_band():
    text = "كلمة " * 100  # 499 chars, 100 words
    assert "OVER the target of 400 characters by 99" in length_report(text, target_chars=400)
    assert "UNDER the 90% band (540–600 characters) by 41" in length_report(text, target_chars=600)
    assert "WITHIN the target band (450–500 characters)" in length_report(text, target_chars=500)
    assert "WITHIN the target band (90–100 words)" in length_report(text, target_words=100)


def test_report_without_target_has_no_band():
    report = length_report(DOC)
    assert "OVER" not in report and "UNDER" not in report and "WITHIN" not in report
    assert "Per section" in report


def test_arabic_before_after_line_uses_latin_digits():
    line = describe_ar(measure("أ ب ج د"), measure("أ ب"))
    assert line.startswith("الطول قبل: 7 حرفاً و4 كلمة")
    assert "وبعد: 3 حرفاً و2 كلمة" in line


@pytest.mark.parametrize("text, expected", [
    ("لخّصها إلى 50% من حجمها الحالي", 50),
    ("٣٠٪ منها", 30),
    ("خلها 70 بالمئة من حجمها", 70),
    ("40 في المية من الأصل", 40),
    ("نصف حجمها", 50),
    ("نص حجمها", 50),
    ("نصفها", 50),
    ("بنصفها", 50),
    ("ثلثي الحجم", 67),
    ("ربعها", 25),
    ("70% منها لا عفوا 30% منها", 30),  # the correction wins
    # a share of something else, or a bare share: not read by code
    ("ضريبة 15٪ على المبلغ", None),
    ("نصف المبلغ", None),
    ("الربع الأول من السنة", None),
    ("٣٠٪", None),
    ("الثلث", None),
    ("لخص النص", None),
    ("مثلث", None),
    ("150% من حجمها", None),
    ("", None),
])
def test_parse_percent(text, expected):
    assert parse_percent(text) == expected


@pytest.mark.parametrize("text, expected", [
    ("اختصرها إلى ٥٠٠٠ حرف", (5000, None)),
    ("في حدود 800 كلمة", (None, 800)),
    ("٥ آلاف حرف", (5000, None)),
    ("2.5 ألف كلمة", (None, 2500)),
    ("٢٫٥ ألف حرف", (2500, None)),
    ("5,000 حرفاً", (5000, None)),
    # not a size
    ("لخصها مع نقل البند 3 حرفياً", (None, None)),
    ("المادة 77 حرفيا كما هي", (None, None)),
    ("اكتب 5 كلمات مفتاحية", (None, None)),
    ("الدعوى رقم 4870553998", (None, None)),
])
def test_parse_target_reads_only_real_sizes(text, expected):
    from agents.artifact_editor.length import parse_target
    assert parse_target(text) == expected
