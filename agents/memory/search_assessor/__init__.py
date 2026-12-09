"""Search assessor — Layer 4 Memory, tier_2 (.claude/plans/search_assessor_threads.md).

After each deep-search report it scores the user's request and the file's threads
(1–5, lean, what would close the gap) and drafts follow-up questions; after a
«بحث شامل» merger, a merge-mode run unifies the searches. It writes
``search_assessments`` + ``conversation_threads``; with the «أسئلة المتابعة» sheet
on (§15) it runs beside the responder and its kept questions go under the reply
(``conversation_questions``).
"""
from .runner import (
    FOLLOW_UP_CEILING_S,
    BesideAssessment,
    pending_search_assessment,
    run_merge_assessment,
    run_search_assessment,
    schedule_merge_assessment,
    schedule_search_assessment,
    start_beside_assessment,
    wait_for_questions,
)

__all__ = [
    "BesideAssessment",
    "FOLLOW_UP_CEILING_S",
    "pending_search_assessment",
    "run_merge_assessment",
    "run_search_assessment",
    "schedule_merge_assessment",
    "schedule_search_assessment",
    "start_beside_assessment",
    "wait_for_questions",
]
