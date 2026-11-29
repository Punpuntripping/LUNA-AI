"""writer_planner: an item the router attached is listed once (2026-11-28).

The router's ``attached_items`` are items of the same conversation, and
``prior_artifacts`` is every item of the conversation, so an attached file was
listed twice — in ``<attached_items>`` and again in ``<prior_artifacts>``, the same
WI line and summary. It is now listed once, in ``<attached_items>``; the alias map
still holds both lists. Runs under plain pytest (CI).
"""
from __future__ import annotations

from agents.models import WorkspaceItemSnapshot
from agents.writer_planner import prompts as wp_prompts
from agents.writer_planner.deps import build_writer_planner_deps
from backend.app.services.writer_planner_context import ArtifactSummaryView


def _view(item_id: str, seq: int, kind: str, title: str) -> ArtifactSummaryView:
    return ArtifactSummaryView(
        item_id=item_id, kind=kind, title=title, summary=f"ملخص {title}",
        word_count=100, created_at="2026-11-28T10:00:00Z", wi_seq=seq,
    )


def _snapshot(item_id: str, seq: int, title: str) -> WorkspaceItemSnapshot:
    return WorkspaceItemSnapshot(
        item_id=item_id, wi_seq=seq, kind="attachment", title=title,
        content_md="نص الملف", summary=f"ملخص {title}",
    )


PRIOR = [
    _view("s1", 3, "agent_search", "تقرير البحث"),
    _view("f1", 1, "attachment", "صك الحكم"),
    _view("f2", 2, "attachment", "لائحة الدعوى"),
]


def _deps(attached):
    return build_writer_planner_deps(
        supabase=object(), user_id="u1", conversation_id="c1", intent="اكتب مذكرة",
        attached_items=attached, prior_artifacts=PRIOR,
    )


def _block(text: str, tag: str) -> str:
    return text[text.index(f"<{tag}>"):text.index(f"</{tag}>")]


def test_an_attached_file_is_listed_once_in_attached_items() -> None:
    text = wp_prompts.build_writer_planner_instructions(_deps([_snapshot("f1", 1, "صك الحكم")]))
    assert text.count("  - WI-1 |") == 1
    assert "  - WI-1 |" in _block(text, "attached_items")
    prior = _block(text, "prior_artifacts")
    assert "WI-1" not in prior
    assert "  - WI-3 |" in prior and "  - WI-2 |" in prior  # the rest stay


def test_the_alias_map_still_resolves_every_item() -> None:
    deps = _deps([_snapshot("f1", 1, "صك الحكم")])
    assert [deps.resolve_wi_alias(f"WI-{n}") for n in (1, 2, 3)] == ["f1", "f2", "s1"]


def test_nothing_attached_lists_every_prior_item_as_before() -> None:
    text = wp_prompts.build_writer_planner_instructions(_deps([]))
    assert _block(text, "prior_artifacts") == "<prior_artifacts>\n" + wp_prompts._render_prior_artifacts(PRIOR) + "\n"
    assert _block(text, "attached_items") == "<attached_items>\n(none)\n"


def test_every_prior_item_attached_leaves_prior_empty() -> None:
    attached = [_snapshot(v.item_id, v.wi_seq, v.title) for v in PRIOR]
    text = wp_prompts.build_writer_planner_instructions(_deps(attached))
    assert _block(text, "prior_artifacts") == "<prior_artifacts>\n(none)\n"
    assert all(text.count(f"  - WI-{n} |") == 1 for n in (1, 2, 3))
