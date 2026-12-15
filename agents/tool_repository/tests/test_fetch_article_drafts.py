"""``fetch_article`` on a consultation draft (owner 2026-12-15).

The planner's text and the statute package (the ``statute_articles`` block the
executors and the aggregator read) carry the draft line under the article's
heading. ``content`` stays the verbatim body. A law in force reads as before.
Law names invented. Sync only, no network.
"""
from __future__ import annotations

from datetime import date
from types import SimpleNamespace

import pytest

from agents.tool_repository.fetch_article import (
    accumulate_fetched_article,
    build_statute_package_md,
    fetch_article_result,
)
from agents.tool_repository.tests.test_regulation_versions import (
    FakeSupabase,
    article,
    regulation,
)
from shared.library.reg_status import DRAFT_CONSULTATION_LABEL_AR
from shared.library.supersession import reset_cache

LINE = f"**حالة النظام:** {DRAFT_CONSULTATION_LABEL_AR}"
DRAFT_LAW, LAW = "نظام الأسواق المقترح", "نظام الأسواق"
DRAFT_ID, LAW_ID = "draft-1", "law-1"
BODY = "يجب أن يشتمل السند لأمر على البيانات الآتية."
DAY = date(2026, 12, 15)


@pytest.fixture(autouse=True)
def _clean_cache():
    reset_cache()
    yield
    reset_cache()


def _client() -> FakeSupabase:
    return FakeSupabase({
        "regulations_v2": [
            regulation(DRAFT_ID, DRAFT_LAW, status_class="consultation_ended"),
            regulation(LAW_ID, LAW),
        ],
        "articles_v2": [article(DRAFT_ID, "264", BODY), article(LAW_ID, "264", BODY)],
        "chunks_v2": [],
    })


def test_a_draft_article_says_so_under_its_header():
    result = fetch_article_result(_client(), DRAFT_LAW, "264", today=DAY)
    assert result.status == "ok"
    assert result.text == f"## نص المادة 264 من {DRAFT_LAW}\n\n{LINE}\n\n{BODY}"
    assert result.draft_md == LINE
    assert result.content == BODY          # the pinned body stays verbatim


def test_a_law_in_force_reads_as_before():
    result = fetch_article_result(_client(), LAW, "264", today=DAY)
    assert result.text == f"## نص المادة 264 من {LAW}\n\n{BODY}"
    assert result.draft_md == ""


def test_an_unreadable_status_is_no_line_and_the_article_still_returns():
    client = _client()
    real = client.table

    def table(name):
        query = real(name)
        if name == "regulations_v2":
            query.in_ = lambda *_a: (_ for _ in ()).throw(RuntimeError("down"))
        return query

    client.table = table
    result = fetch_article_result(client, DRAFT_LAW, "264", today=DAY)
    assert result.status == "ok" and "حالة النظام" not in result.text


def test_the_statute_package_carries_the_line_for_the_draft_only():
    deps = SimpleNamespace(_fetched_articles=[])
    for name, draft in ((DRAFT_LAW, LINE), (LAW, "")):
        accumulate_fetched_article(
            deps, reg_name=name, article_number="264", content=BODY, confidence="high", draft_md=draft,
        )
    assert "draft_md" not in deps._fetched_articles[1]
    package = build_statute_package_md(deps._fetched_articles)
    assert f"## نص المادة 264 من {DRAFT_LAW}\n\n{LINE}\n\n{BODY}" in package
    assert f"## نص المادة 264 من {LAW}\n\n{BODY}" in package
    assert package.count("حالة النظام") == 1
