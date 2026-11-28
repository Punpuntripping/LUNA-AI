-- Migration 236: raise the per-conversation workspace item cap 15 → 45.
--
-- Owner request 2026-11-24. Rewrites ONLY the number (and the HINT text) in
-- enforce_artifact_cap() from 031 — same counted kinds (agent_search,
-- agent_writing, note), same soft-delete exclusion, same exception name. The
-- trigger trg_workspace_items_cap is untouched (it already points at this
-- function).
--
-- The app keeps its own copy of the number: agents/orchestrator.py
-- `_WORKSPACE_CAP` (the pre-flight that refuses a deep_search / writing run
-- before it starts). Apply THIS migration BEFORE deploying the backend: with
-- the DB at 45 and the old backend at 15 nothing breaks (the pre-flight still
-- stops at 15); the reverse order would let a run start at 15–44 items and
-- then fail at publish after the user has paid for it.
--
-- Known mismatch, NOT changed here: the app pre-flight skips pinned memos
-- (kind='note', metadata.subtype='memo'); this trigger counts them.
--
-- Rollback: re-run with `cap INTEGER := 15` (and the old HINT).
-- Idempotent.

CREATE OR REPLACE FUNCTION public.enforce_artifact_cap()
RETURNS TRIGGER AS $$
DECLARE
    cap     INTEGER := 45;
    counted INTEGER;
BEGIN
    IF NEW.kind NOT IN ('agent_search', 'agent_writing', 'note') THEN
        RETURN NEW;
    END IF;

    SELECT COUNT(*) INTO counted
        FROM public.workspace_items
        WHERE conversation_id = NEW.conversation_id
          AND deleted_at IS NULL
          AND kind IN ('agent_search', 'agent_writing', 'note');

    IF counted >= cap THEN
        RAISE EXCEPTION 'workspace_items_cap_exceeded'
            USING ERRCODE = '23514',
                  HINT = 'Conversation has reached the 45-item limit. Delete an item before creating new ones.';
    END IF;

    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

COMMENT ON FUNCTION public.enforce_artifact_cap() IS
    'Caps counted workspace_items (agent_search, agent_writing, note) at 45 per conversation (was 15, migration 031 → 236). Soft-deleted rows excluded; attachment/convo_context/references exempt. Raises workspace_items_cap_exceeded (errcode 23514) on violation.';
