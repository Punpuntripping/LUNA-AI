-- ============================================================================
-- 257 — Drafts become threads; the writer planner's session; writer questions
-- Plan: .claude/plans/writer_lead_drafts.md §3.1, §3.4, §3.5
-- ============================================================================
--
-- WHAT ────────────────────────────────────────────────────────────────────────
--   1. workspace_items gains four nullable columns, used by kind='agent_writing'
--      only:
--        draft_thread_id   the thread = the item_id of its FIRST draft
--        draft_no          1, 2, 3 … inside the thread (never reused)
--        based_on_item_id  the draft this one was built on (may sit in another
--                          thread; no foreign key: history survives the item)
--        change_label      what changed, one short line, stored REAL
--      The numbers come from ONE trigger function, assign_workspace_item_draft(),
--      so no writer can race another. It also covers old code: an insert that says
--      nothing about threads is draft 1 of its own thread.
--   2. enforce_artifact_cap(): a thread counts ONCE toward the 45 items, and the
--      next draft of a live thread is never refused.
--   3. Backfill: every live agent_writing row = draft 1 of its own thread.
--   4. writer_sessions: one row per conversation — is the writer planner holding
--      the conversation, its notes, the document it last worked on, and the request
--      waiting for the user's answers.
--   5. conversation_questions gains asked_by ('search' | 'writer'), multi, and
--      request_id (the writer request the question belongs to).
--
-- SAFE BEFORE / AFTER THE CODE ────────────────────────────────────────────────
--   Every column is nullable or has a default. Code from before this file keeps
--   working on the new schema, and the new code does not touch the new columns
--   while WRITER_LEAD_ENABLED is off. Apply this BEFORE turning the flag on.
--
-- SECURITY / RLS ──────────────────────────────────────────────────────────────
--   writer_sessions: RLS on, owner SELECT policy, no grant to anon /
--   authenticated (migration 238 stance). service_role reads and writes.
--
-- LOCKS ───────────────────────────────────────────────────────────────────────
--   ALTER TABLE takes ACCESS EXCLUSIVE on workspace_items until COMMIT. The table
--   holds a few thousand rows; the backfill touches the agent_writing ones and
--   writes no text. lock_timeout stops the file rather than queueing behind a long
--   transaction. Apply at a quiet hour.
--
-- Run as postgres (DISABLE TRIGGER needs ownership), as ONE statement batch.
-- IDEMPOTENT: safe to run twice.
-- ROLLBACK (flag off first):
--   DROP TRIGGER assign_workspace_item_draft ON public.workspace_items;
--   DROP FUNCTION public.assign_workspace_item_draft();
--   re-run migration 236 (the cap as it was);
--   DROP TABLE public.writer_sessions;
--   DELETE FROM public.conversation_questions WHERE asked_by = 'writer';
--   ALTER TABLE public.conversation_questions DROP COLUMN asked_by, DROP COLUMN multi,
--     DROP COLUMN request_id;
--   ALTER TABLE public.workspace_items DROP COLUMN draft_thread_id, DROP COLUMN draft_no,
--     DROP COLUMN based_on_item_id, DROP COLUMN change_label;
-- ============================================================================

BEGIN;

SET LOCAL lock_timeout = '5s';

-- ── preflight ───────────────────────────────────────────────────────────────
DO $$
BEGIN
    IF to_regprocedure('public.update_updated_at()') IS NULL THEN
        RAISE EXCEPTION '257: public.update_updated_at() not found';
    END IF;
    IF to_regclass('public.conversation_questions') IS NULL THEN
        RAISE EXCEPTION '257: public.conversation_questions not found (apply 238 first)';
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM pg_trigger
         WHERE tgrelid = 'public.workspace_items'::regclass
           AND tgname = 'trg_workspace_items_cap' AND NOT tgisinternal
    ) THEN
        RAISE EXCEPTION '257: trg_workspace_items_cap not found on workspace_items';
    END IF;
END $$;

-- ── 1. columns ──────────────────────────────────────────────────────────────
ALTER TABLE public.workspace_items
    ADD COLUMN IF NOT EXISTS draft_thread_id  uuid,
    ADD COLUMN IF NOT EXISTS draft_no         integer,
    ADD COLUMN IF NOT EXISTS based_on_item_id uuid,
    ADD COLUMN IF NOT EXISTS change_label     text;

DO $$
BEGIN
    ALTER TABLE public.workspace_items
        ADD CONSTRAINT workspace_items_draft_chk CHECK (
            (kind = 'agent_writing'
             AND (draft_thread_id IS NULL) = (draft_no IS NULL)
             AND (draft_no IS NULL OR draft_no >= 1))
            OR (kind <> 'agent_writing'
                AND draft_thread_id IS NULL AND draft_no IS NULL
                AND based_on_item_id IS NULL AND change_label IS NULL)
        );
EXCEPTION WHEN duplicate_object THEN NULL;
END $$;

COMMENT ON COLUMN public.workspace_items.draft_thread_id IS
    'agent_writing only: the draft thread = item_id of its first draft. Set by assign_workspace_item_draft(). No FK: the first draft may be deleted.';
COMMENT ON COLUMN public.workspace_items.draft_no IS
    'agent_writing only: 1-based number inside the thread, assigned by assign_workspace_item_draft(). A deleted draft keeps its number.';
COMMENT ON COLUMN public.workspace_items.based_on_item_id IS
    'agent_writing only: the draft this one was built on; may be in another thread. No FK on purpose (history).';
COMMENT ON COLUMN public.workspace_items.change_label IS
    'agent_writing only: one short line saying what changed, shown on the draft. Stored real.';

-- ── 2. the cap counts a thread once ─────────────────────────────────────────
-- Before anything can put a second draft in a thread. Same counted kinds, number,
-- exception and errcode as 236. COALESCE: a row from before the backfill is its
-- own thread.
CREATE OR REPLACE FUNCTION public.enforce_artifact_cap()
RETURNS TRIGGER AS $$
DECLARE
    cap     INTEGER := 45;
    counted INTEGER;
BEGIN
    IF NEW.kind NOT IN ('agent_search', 'agent_writing', 'note') THEN
        RETURN NEW;
    END IF;

    -- The next draft of a live thread takes no new slot.
    IF NEW.kind = 'agent_writing' AND NEW.draft_thread_id IS NOT NULL AND EXISTS (
        SELECT 1 FROM public.workspace_items w
         WHERE w.conversation_id = NEW.conversation_id
           AND w.deleted_at IS NULL
           AND w.kind = 'agent_writing'
           AND COALESCE(w.draft_thread_id, w.item_id) = NEW.draft_thread_id
    ) THEN
        RETURN NEW;
    END IF;

    SELECT COUNT(DISTINCT CASE WHEN kind = 'agent_writing'
                               THEN COALESCE(draft_thread_id, item_id)
                               ELSE item_id END) INTO counted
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
    'Caps counted workspace_items (agent_search, agent_writing, note) at 45 per conversation (236); a draft thread counts once, whatever its number of drafts (257). Soft-deleted rows excluded; attachment/convo_context/references/pinned_texts exempt. Raises workspace_items_cap_exceeded (errcode 23514) on violation.';

-- ── 3. numbering ────────────────────────────────────────────────────────────
CREATE OR REPLACE FUNCTION public.assign_workspace_item_draft()
RETURNS TRIGGER
LANGUAGE plpgsql
AS $$
BEGIN
    IF NEW.kind <> 'agent_writing' THEN
        RETURN NEW;
    END IF;

    -- No thread named: this is draft 1 of a new thread.
    IF NEW.draft_thread_id IS NULL OR NEW.draft_thread_id = NEW.item_id THEN
        NEW.draft_thread_id := NEW.item_id;
        NEW.draft_no        := 1;
        RETURN NEW;
    END IF;

    -- One insert at a time per thread; the lock goes at commit / rollback.
    PERFORM pg_advisory_xact_lock(
        hashtext('workspace_items_draft:' || NEW.draft_thread_id::text)
    );

    -- Deleted drafts count: a number is never reused. The thread must be this
    -- user's, in this conversation — the service_role client bypasses RLS.
    SELECT MAX(COALESCE(w.draft_no, 1)) + 1
      INTO NEW.draft_no
      FROM public.workspace_items w
     WHERE COALESCE(w.draft_thread_id, w.item_id) = NEW.draft_thread_id
       AND w.kind = 'agent_writing'
       AND w.user_id = NEW.user_id
       AND w.conversation_id IS NOT DISTINCT FROM NEW.conversation_id;

    IF NEW.draft_no IS NULL THEN
        RAISE EXCEPTION 'workspace_items_draft_thread_unknown'
            USING ERRCODE = '23503',
                  HINT = 'draft_thread_id names no draft of this user in this conversation.';
    END IF;

    RETURN NEW;
END;
$$;

COMMENT ON FUNCTION public.assign_workspace_item_draft() IS
    'BEFORE INSERT on workspace_items: the ONLY place draft numbers are assigned. No draft_thread_id = draft 1 of a new thread; else the next number of that thread, under pg_advisory_xact_lock. Refuses a thread of another user or conversation.';

-- BEFORE INSERT triggers fire in name order: this one sorts before
-- trg_workspace_items_cap, which reads draft_thread_id.
CREATE OR REPLACE TRIGGER assign_workspace_item_draft
    BEFORE INSERT ON public.workspace_items
    FOR EACH ROW EXECUTE FUNCTION public.assign_workspace_item_draft();

-- ── 4. backfill ─────────────────────────────────────────────────────────────
-- updated_at must not move (the viewer footer reads it, the editor locks on it),
-- and the summary trigger would only compare two equal texts.
ALTER TABLE public.workspace_items
    DISABLE TRIGGER update_artifacts_updated_at,
    DISABLE TRIGGER trg_workspace_items_invalidate_summary;
UPDATE public.workspace_items
   SET draft_thread_id = item_id, draft_no = 1
 WHERE kind = 'agent_writing' AND deleted_at IS NULL AND draft_thread_id IS NULL;
ALTER TABLE public.workspace_items
    ENABLE TRIGGER update_artifacts_updated_at,
    ENABLE TRIGGER trg_workspace_items_invalidate_summary;

CREATE UNIQUE INDEX IF NOT EXISTS workspace_items_draft_unique
    ON public.workspace_items (draft_thread_id, draft_no)
    WHERE draft_thread_id IS NOT NULL;

-- ── 5. writer_sessions ──────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS public.writer_sessions (
    conversation_id uuid        PRIMARY KEY REFERENCES public.conversations(conversation_id) ON DELETE CASCADE,
    user_id         uuid        NOT NULL REFERENCES public.users(user_id) ON DELETE CASCADE,
    held            boolean     NOT NULL DEFAULT false,
    notes_md        text        NOT NULL DEFAULT '',
    last_item_id    uuid,
    pending_request jsonb,
    created_at      timestamptz NOT NULL DEFAULT now(),
    updated_at      timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT writer_sessions_pending_chk CHECK (
        pending_request IS NULL OR jsonb_typeof(pending_request) = 'object'
    )
);

CREATE INDEX IF NOT EXISTS writer_sessions_user_id_idx
    ON public.writer_sessions (user_id);

CREATE OR REPLACE TRIGGER trg_writer_sessions_updated_at
    BEFORE UPDATE ON public.writer_sessions
    FOR EACH ROW EXECUTE FUNCTION public.update_updated_at();

ALTER TABLE public.writer_sessions ENABLE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS writer_sessions_select_own ON public.writer_sessions;
CREATE POLICY writer_sessions_select_own ON public.writer_sessions FOR SELECT
    USING (user_id = (SELECT u.user_id FROM users u WHERE u.auth_id = (SELECT auth.uid())));

REVOKE ALL ON TABLE public.writer_sessions FROM anon, authenticated;
GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE public.writer_sessions TO service_role;

COMMENT ON TABLE public.writer_sessions IS
    'One row per conversation: does the writer planner hold it, its saved notes, the draft it last worked on, and the request waiting for the user''s answers (plan writer_lead_drafts.md §3.4). Text stored real. service_role only.';
COMMENT ON COLUMN public.writer_sessions.held IS
    'true = the next message goes to the writer planner, which may hand it back to the router.';
COMMENT ON COLUMN public.writer_sessions.last_item_id IS
    'The draft last written, changed or opened. No FK on purpose: the draft may be deleted.';
COMMENT ON COLUMN public.writer_sessions.pending_request IS
    '{request_id, message, action, target_item_id, question_ids, asked_at, …} — the request the writer questions belong to. NULL when nothing waits. asked_at decides who gets a typed message (planner for 10 minutes, then the router); answers from the sheet always start the writing.';

-- ── 6. writer questions ─────────────────────────────────────────────────────
ALTER TABLE public.conversation_questions
    ADD COLUMN IF NOT EXISTS asked_by   text    NOT NULL DEFAULT 'search',
    ADD COLUMN IF NOT EXISTS multi      boolean NOT NULL DEFAULT false,
    ADD COLUMN IF NOT EXISTS request_id uuid;

DO $$
BEGIN
    ALTER TABLE public.conversation_questions
        ADD CONSTRAINT conversation_questions_asked_by_chk CHECK (asked_by IN ('search', 'writer'));
EXCEPTION WHEN duplicate_object THEN NULL;
END $$;

COMMENT ON COLUMN public.conversation_questions.asked_by IS
    'Who asked: search (the search assessor) or writer (the writer planner, before writing).';
COMMENT ON COLUMN public.conversation_questions.multi IS
    'The user may pick several options; answer.choices then holds them.';
COMMENT ON COLUMN public.conversation_questions.request_id IS
    'The writer request (writer_sessions.pending_request.request_id) waiting on this question. Also set on a search question the writer reuses, which keeps asked_by = search.';

-- ── verify ──────────────────────────────────────────────────────────────────
DO $$
DECLARE
    v_left int;
    v_off  int;
    v_open text;
BEGIN
    SELECT count(*) INTO v_left FROM public.workspace_items
     WHERE kind = 'agent_writing' AND deleted_at IS NULL
       AND (draft_thread_id IS NULL OR draft_no IS NULL);
    IF v_left <> 0 THEN
        RAISE EXCEPTION '257: % live drafts have no thread', v_left;
    END IF;

    SELECT count(*) INTO v_off FROM pg_trigger
     WHERE tgrelid = 'public.workspace_items'::regclass AND NOT tgisinternal AND tgenabled = 'D';
    IF v_off <> 0 THEN
        RAISE EXCEPTION '257: % triggers left disabled on workspace_items', v_off;
    END IF;

    IF NOT (SELECT relrowsecurity FROM pg_class WHERE oid = 'public.writer_sessions'::regclass) THEN
        RAISE EXCEPTION '257: RLS not enabled on writer_sessions';
    END IF;

    SELECT string_agg(r.role, ', ') INTO v_open
      FROM (VALUES ('anon'), ('authenticated')) AS r(role)
     WHERE has_table_privilege(r.role, 'public.writer_sessions', 'SELECT, INSERT, UPDATE, DELETE');
    IF v_open IS NOT NULL THEN
        RAISE EXCEPTION '257: client role has privileges on writer_sessions: %', v_open;
    END IF;

    RAISE NOTICE '257 OK';
END $$;

COMMIT;
