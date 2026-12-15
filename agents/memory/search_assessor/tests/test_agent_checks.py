"""What the model is asked to fix (``problems``) and what code fixes (``clean``)."""
from __future__ import annotations

from agents.memory.search_assessor.agent import WHY_OPEN_MAX, clean, problems

from .helpers import asked, card, merge_input, output, point, question, search_input, thread


def _cards(n: int = 3):
    return [card(i) for i in range(1, n + 1)]


def test_a_clean_output_has_no_problems() -> None:
    inp = search_input(_cards())
    out = output(threads=[thread("T1", 3), thread("T2", 5)])
    assert problems(inp, out) == []


def test_unknown_and_repeated_threads() -> None:
    inp = search_input(_cards(2))
    found = problems(inp, output(threads=[thread("T9"), thread("T1"), thread("T1")]))
    assert any("`T9` is not a thread id" in p for p in found)
    assert any("`T1` appears twice" in p for p in found)


def test_search_mode_has_no_score_one() -> None:
    found = problems(search_input(_cards()), output(threads=[thread("T1", 1)]))
    assert any("score 1 is for a thread no search dealt with" in p for p in found)


def test_merge_mode_needs_every_thread_and_allows_one() -> None:
    inp = merge_input(_cards(3))
    found = problems(inp, output(threads=[thread("T1", 1), thread("T2")]))
    assert any("missing: T3" in p for p in found)
    assert not any("score 1" in p for p in found)


def test_score_and_missing_must_agree() -> None:
    inp = search_input(_cards())
    out = output(threads=[
        thread("T1", 5, missing="شيء"),
        thread("T2", 3, missing=""),
        thread("T3", 4, finding=""),
    ])
    found = problems(inp, out)
    assert any("`T1`: score 5 means nothing is missing" in p for p in found)
    assert any("`T2`: below 5, `missing`" in p for p in found)
    assert any("`T3`: at score 4, `finding`" in p for p in found)


def test_search_gap_needs_a_hint() -> None:
    found = problems(search_input(), output(request=point(3, search_hint="")))
    assert any("`request`: `closes_with` = search needs a `search_hint`" in p for p in found)


def test_a_question_says_why_it_is_still_open() -> None:
    found = problems(search_input(), output(questions=[question(why_open=" ")]))
    assert any("question 1: `why_open`" in p for p in found)


def test_choice_questions_carry_choices() -> None:
    found = problems(search_input(), output(questions=[
        question("أي المسارين؟", kind="fork", options=[]),
        question("أيّها أهم؟", kind="priority", thread=None, options=["أ", " "]),
        question("المبلغ 43,700 أم 48,700؟", kind="ocr", options=["43,700", "48,700"]),
        question("متى بُلّغت؟", kind="fact"),
    ]))
    assert any("question 1: a `fork` question carries" in p for p in found)
    assert any("question 2: a `priority` question carries" in p for p in found)
    assert not any("question 3" in p or "question 4" in p for p in found)


def test_request_score_floor() -> None:
    found = problems(search_input(), output(request=point(1, finding="", missing="x")))
    assert any("`request.score` is 2–5" in p for p in found)


def test_clean_drops_bad_threads_in_search_mode() -> None:
    inp = search_input(_cards(2))
    out = clean(inp, output(threads=[thread("T9"), thread("T1"), thread("T1", 4), thread("T2", 1)]))
    assert [t.thread for t in out.threads] == ["T1"]


def test_clean_keeps_score_one_in_merge_mode() -> None:
    out = clean(merge_input(_cards(1)), output(threads=[thread("T1", 1, finding="")]))
    assert [(t.thread, t.score) for t in out.threads] == [("T1", 1)]


def test_clean_clears_a_stray_hint_and_floors_the_request() -> None:
    inp = search_input(_cards(1))
    out = clean(inp, output(
        request=point(1, finding="", missing="x"),
        threads=[thread("T1", 4, closes_with="user", search_hint="لا يلزم")],
    ))
    assert out.request.score == 2
    assert out.threads[0].search_hint == ""


def test_clean_questions() -> None:
    inp = search_input(_cards(1), open_questions=[asked("هل وصلكم الإشعار؟")])
    out = clean(inp, output(questions=[
        question("هل وصلكم الإشعارُ؟"),                       # open already (diacritics differ)
        question("متى وقّعتم العقد؟", thread="T7"),            # unknown thread → None
        question("متى وقعتم العقد"),                           # duplicate of the one above
        question("أيّها أهم؟", kind="priority", thread=None, options=["أ"]),   # one option → none
        question("المبلغ 43,700 أم 48,700؟", kind="ocr", options=["1", "2", "3", "4", "5"], asked_by=["S1"]),
    ]))
    texts = [q.text for q in out.questions]
    assert texts == ["متى وقّعتم العقد؟", "أيّها أهم؟", "المبلغ 43,700 أم 48,700؟"]
    assert out.questions[0].thread is None
    assert out.questions[1].options == []
    assert [o.label for o in out.questions[2].options] == ["1", "2", "3"]   # at most 3
    assert out.questions[2].asked_by == []                  # search mode
    assert out.dropped_questions == []


def test_clean_caps_questions_per_mode() -> None:
    many = [question(f"سؤال رقم {i} عن واقعة"+"ة"*i) for i in range(20)]
    assert len(clean(search_input(_cards(1)), output(questions=many)).questions) == 5   # D12
    merged = clean(merge_input(_cards(1), n_searches=3), output(questions=many))
    assert len(merged.questions) == 12                                                  # D13: 3 × 4


def test_clean_sorts_by_priority_before_the_cap() -> None:
    qs = [question(f"سؤال {i} " + "ب" * i, priority=p) for i, p in enumerate([1, 2, 1, 3, 2, 1, 3])]
    kept = clean(search_input(_cards(1)), output(questions=qs)).questions
    assert [q.priority for q in kept] == [3, 3, 2, 2]      # تكميلي never kept (D26)
    # within a level the model's order stands
    assert [q.text for q in kept[:2]] == [qs[3].text, qs[6].text]


def test_priority_is_one_to_three() -> None:
    import pytest
    from pydantic import ValidationError

    for bad in (0, 4):
        with pytest.raises(ValidationError):
            question(priority=bad)


def test_clean_filters_asked_by_in_merge_mode() -> None:
    inp = merge_input(_cards(1), n_searches=2)
    out = clean(inp, output(questions=[question(asked_by=["S1", "S9", "S2"])]))
    assert out.questions[0].asked_by == ["S1", "S2"]


def test_a_document_question_names_the_paper() -> None:
    found = problems(search_input(), output(questions=[
        question("أرفق صك الحكم", kind="document", document=""),
        question("أرفق العقد", kind="document", document="العقد"),
    ]))
    assert any("question 1: a `document` question names the paper" in p for p in found)
    assert not any("question 2" in p for p in found)


def test_clean_gives_fact_and_document_no_choices() -> None:
    out = clean(search_input(_cards(1)), output(questions=[
        question("متى بُلّغت بالقرار؟", kind="fact", options=["أمس", "اليوم"]),
        question("أرفق صك الحكم", kind="document", document=" صك الحكم ", options=["نعم", "لا"]),
        question("أي المسارين؟", kind="fork", document="ورقة", options=["أ", "ب"]),
    ]))
    assert [q.options for q in out.questions[:2]] == [[], []]
    assert out.questions[1].document == "صك الحكم"
    assert out.questions[2].document == ""                   # only document questions name a paper
    assert [o.label for o in out.questions[2].options] == ["أ", "ب"]


def test_clean_caps_why_open() -> None:
    """A stored row once held a 12,798-character why_open: a model repetition loop."""
    loop = "لم يرد في الطلب ولا في الذاكرة " * 500
    out = clean(search_input(_cards(1)), output(questions=[
        question("متى بُلّغت بالقرار؟", why_open=loop),
        question("من الخصم؟", why_open="  لم يرد في الطلب.  "),
    ]))
    assert len(out.questions[0].why_open) <= WHY_OPEN_MAX and out.questions[0].why_open.endswith("…")
    assert out.questions[1].why_open == "لم يرد في الطلب."


def test_choice_labels_are_unique() -> None:
    out = clean(search_input(_cards(1)), output(questions=[
        question("أي المسارين؟", kind="fork", options=["الأول", "الأوّل", "الثاني"]),
    ]))
    assert [o.label for o in out.questions[0].options] == ["الأول", "الثاني"]


def test_closed_questions_only_open_or_pending_ids() -> None:
    inp = search_input(_cards(1), open_questions=[
        asked("س1", 1), asked("س2", 2, status="pending"), asked("س3", 3, status="answered", answer="نعم"),
    ])
    found = problems(inp, output().model_copy(update={"closed_questions": ["Q2", "Q3", "Q9"]}))
    assert any("`Q3` in `closed_questions`" in p for p in found)
    assert any("`Q9` in `closed_questions`" in p for p in found)
    assert not any("`Q2`" in p for p in found)
    out = clean(inp, output().model_copy(update={"closed_questions": ["Q2", "Q1", "Q2", "Q3", "Q9"]}))
    assert out.closed_questions == ["Q2", "Q1"]


def test_an_answered_question_is_not_asked_again() -> None:
    inp = search_input(_cards(1), open_questions=[asked("متى بُلّغت؟", status="answered", answer="أمس")])
    out = clean(inp, output(questions=[question("متى بُلّغت؟"), question("من الخصم؟")]))
    assert [q.text for q in out.questions] == ["من الخصم؟"]
