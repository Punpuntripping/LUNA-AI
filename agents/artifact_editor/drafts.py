"""The editor's edit as the NEXT DRAFT of the document (writer_lead_drafts.md §3.2).

:func:`edit_as_draft` runs the same surgical editor on an in-memory copy of the
draft and inserts the result as a new row; the draft it read is not written.
:func:`insert_next_draft` is that insert — the summary mode uses it too.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass

from agents.artifact_editor.agent import EditorResult, _run_editor
from agents.writer.drafts import KIND, DraftLink, thread_id_of

logger = logging.getLogger(__name__)


@dataclass
class EditOutcome:
    """The editor's result, and the new draft's row when one was saved."""

    result: EditorResult
    row: dict | None = None


def insert_next_draft(
    supabase,
    *,
    source: dict,
    source_id: str,
    user_id: str,
    conversation_id: str | None,
    message_id: str | None,
    content_md: str,
    change_label: str | None,
    origin_key: str,
    new_document: bool = False,
) -> dict:
    """Insert ``content_md`` (REAL text) as the next draft of ``source``'s thread.

    A user's note has no thread: a change to it becomes draft 1 of a new document,
    built on the note. ``origin_key`` is the metadata key naming the source row
    (``edited_from`` / ``summarized_from`` / ``copied_from``). ``new_document``: draft 1
    of a document of its own, built on the source.
    """
    from backend.app.services.workspace_service import create_workspace_item

    metadata = dict(source.get("metadata") or {})
    for key in ("revised_from", "summarized_from", "edited_from", "copied_from"):
        metadata.pop(key, None)
    metadata[origin_key] = source_id
    metadata.setdefault("subtype", "memo")
    link = DraftLink(
        thread_id=None if new_document else thread_id_of({**source, "item_id": source_id}),
        based_on_item_id=source_id,
        change_label=change_label,
    )
    return create_workspace_item(
        supabase,
        user_id,
        kind=KIND,
        created_by="agent",
        title=(source.get("title") or "").strip() or "مستند",
        conversation_id=conversation_id,
        case_id=source.get("case_id"),
        message_id=message_id,
        agent_family=source.get("agent_family") or "writing",
        content_md=content_md,
        metadata=metadata,
        describe_query=source.get("describe_query"),
        **link.columns(),
    )


def _failed(text: str) -> EditOutcome:
    return EditOutcome(result=EditorResult(status="failed", change_summary=text))


async def edit_as_draft(
    supabase,
    *,
    item_id: str,
    user_message: str,
    task: str,
    user_id: str,
    conversation_id: str,
    conversation_memory_md: str | None = None,
    message_id: str | None = None,
    change_label: str | None = None,
    planner_note: str | None = None,
) -> EditOutcome:
    """Apply one edit to a copy of ``item_id`` and save it as the next draft.

    Never raises. Nothing is saved unless the editor changed the text; the source
    draft is untouched on every path.
    """
    from agents.artifact_editor.summarize import _copy_references, _fetch_source

    try:
        source = _fetch_source(supabase, item_id, user_id, conversation_id, with_thread=True)
    except Exception as exc:  # noqa: BLE001
        logger.warning("edit_as_draft: fetch failed for %s: %s", item_id, exc)
        source = None
    if not source:
        return _failed("العنصر غير موجود في مساحة العمل أو تم حذفه — لم يتغيّر شيء.")

    result, deps = await _run_editor(
        supabase,
        item_id=item_id,
        user_message=user_message,
        task=task,
        user_id=user_id,
        conversation_id=conversation_id,
        conversation_memory_md=conversation_memory_md,
        copy_only=True,
        planner_note=planner_note,
    )
    edited = deps.current_md if deps is not None else None
    if edited is None or edited == deps.artifact_content_md:
        if result.status == "edited":
            result = EditorResult(status="no_change", change_summary="لم يتغيّر شيء في المستند.")
        return EditOutcome(result=result)
    if result.status != "edited":
        # The edit was applied to the copy and the run broke after it: the copy is
        # a whole document, so it is kept — as the in-place editor's write was.
        result = EditorResult(status="edited", change_summary="عُدّل المستند في مسودة جديدة.")

    from backend.app.services.masking_service import active_codec, decode_text

    codec = active_codec()
    real = decode_text(codec, edited, emit=False) if codec is not None else edited
    try:
        row = insert_next_draft(
            supabase, source=source, source_id=item_id, user_id=str(user_id),
            conversation_id=conversation_id, message_id=message_id, content_md=real,
            change_label=change_label, origin_key="edited_from",
        )
    except Exception as exc:  # noqa: BLE001
        logger.error("edit_as_draft: insert failed for %s: %s", item_id, exc, exc_info=True)
        return _failed("تعذّر حفظ المسودة الجديدة — لم يتغيّر شيء. يمكن إعادة المحاولة.")
    new_id = str(row.get("item_id") or "")
    if not new_id:
        return _failed("تعذّر حفظ المسودة الجديدة — لم يتغيّر شيء.")
    _copy_references(supabase, item_id, new_id)
    return EditOutcome(result=result, row=row)


__all__ = ["EditOutcome", "edit_as_draft", "insert_next_draft"]
