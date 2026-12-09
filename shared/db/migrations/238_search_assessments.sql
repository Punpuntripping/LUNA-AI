-- ============================================================================
-- 238 — Search assessor: per-search assessments, per-conversation thread scores,
--       and the follow-up questions put to the user («أسئلة المتابعة»)
-- Plan: .claude/plans/search_assessor_threads.md §8 (owner decisions D1–D19)
--       and §15 (phase 3, the «أسئلة المتابعة» sheet, D20–D35; storage §15.3)
-- ============================================================================
--
-- WHAT ────────────────────────────────────────────────────────────────────────
--   search_assessments — one row per assessed workspace item:
--     mode 'search' → a deep-search report (ordinary, or one search inside a
--     «بحث شامل»); mode 'merge' → the «بحث شامل» merged item. Holds the request's
--     score, the threads the report dealt with, the assessor's RAW follow-up
--     questions (review + merge input; a «بحث شامل» child search's questions live
--     only here — status open / asked / answered / merged inside the JSON) and, in
--     merge mode, the questions it dropped (review only).
--   conversation_threads — one row per thread (an angle of a map) per
--     conversation: score 1–5, lean, finding, missing, what would close it, the
--     search hint, who wrote it last, the last 10 moves in history. A thread with
--     no row is at score 1 (not searched).
--   conversation_questions (§15.3, D29) — one row per follow-up question
--     ACTUALLY PUT TO THE USER under a deep-search reply: an ordinary search's and
--     a «بحث شامل» merge's, never a «بحث شامل» child search's. Only priority 3
--     (حاسم) and 2 (مهم) — code drops 1 (تكميلي) before storing (D26). Order under
--     the reply = seq. Kinds: fact / ocr / fork / priority / document (D31); 0–3
--     options [{label, description}] (fact and document carry none).
--     status: open → answered (the user answered, answer + answer_message_id)
--                  → pending  (skipped, or ignored by a new message — D28/D33)
--                  → closed   (a later search / merge answered it — closed_by
--                              'search:<item_id>' / 'merge:<item_id>', D34)
--
--   Writers (all service_role): the search assessor (agents/memory/search_assessor)
--   writes assessments + threads, inserts the questions it put to the user and
--   closes the ones a later search answers; the backend (message_service + the
--   questions API) records answers and parks skipped questions. Readers:
--   search_assessments / conversation_threads are still shadow (plan D19);
--   conversation_questions feeds the sheet, the line under the reply and the
--   «الأسئلة المعلقة (n)» pill (behind FOLLOW_UP_QUESTIONS_ENABLED).
--
-- STORE-REAL ──────────────────────────────────────────────────────────────────
--   Rows hold REAL text: the runner decodes the model's output before writing.
--
-- LIFECYCLE ───────────────────────────────────────────────────────────────────
--   * search_assessments cascades from its workspace item, conversation and user.
--   * conversation_threads cascades from its conversation and user. NO foreign key
--     to attachment_angle_maps: a re-analysis replaces the map (new map_id), and
--     the old rows stay as the trail until the carry-over phase (plan §8.3) moves
--     or retires them (retired_at).
--   * conversation_questions cascades from its conversation and user. message_id
--     (the asking reply) and answer_message_id (the answering user message) are
--     SET NULL if that message goes — the row stays as history. NO foreign key on
--     assessment_item_id (history: the report / merged item may be deleted).
--
-- SECURITY / RLS ──────────────────────────────────────────────────────────────
--   RLS ENABLED on all three (absolute rule 6) with owner-scoped SELECT policies,
--   but NO grant to anon / authenticated (migration 195 / 215 / 228 stance): the
--   backend reads and writes as service_role and the browser never touches them
--   (answers go through the backend, never PostgREST). No client INSERT / UPDATE
--   / DELETE policy on purpose. The SELECT policies are inert without a grant;
--   they are there so a deliberate GRANT later restores owner scoping, not an
--   open table.
--
-- NOT verified live (rewritten 2026-12-09 in the feat/search-assessor worktree,
--   without database access): on master 237, 239, 239b, 240, 241 and 242 exist and
--   238 is still free. Before applying, confirm against prod that no
--   public.search_assessments / public.conversation_threads /
--   public.conversation_questions relation exists (migration drift: the folder is
--   not the truth). The PREFLIGHT block below aborts the whole file if the
--   referenced keys or public.update_updated_at() are not what this file expects.
--
-- Dependencies: workspace_items, conversations, messages, users (single-column
--   uuid primary keys), public.update_updated_at() (014). gen_random_uuid() is
--   core since PostgreSQL 13; CREATE OR REPLACE TRIGGER needs PostgreSQL 14+.
-- IDEMPOTENT: CREATE TABLE / INDEX IF NOT EXISTS, CREATE OR REPLACE TRIGGER,
--   DROP POLICY IF EXISTS + CREATE POLICY; ENABLE RLS, REVOKE, GRANT and COMMENT
--   are re-runnable. Safe to run twice.
-- ROLLBACK: DROP TABLE public.conversation_questions, public.conversation_threads,
--           public.search_assessments;
--           (no other object depends on them; the trigger goes with its table)
-- ============================================================================

BEGIN;

SET LOCAL lock_timeout = '5s';

-- ── preflight ───────────────────────────────────────────────────────────────
-- Abort before touching anything if a referenced key or the shared updated_at
-- trigger function is not what this file expects.
DO $$
DECLARE
    v_missing text;
BEGIN
    IF to_regprocedure('public.update_updated_at()') IS NULL THEN
        RAISE EXCEPTION '238: public.update_updated_at() not found';
    END IF;

    SELECT string_agg(t.tbl || '.' || t.col, ', ') INTO v_missing
    FROM (VALUES ('users', 'user_id'),
                 ('conversations', 'conversation_id'),
                 ('messages', 'message_id'),
                 ('workspace_items', 'item_id')) AS t(tbl, col)
    WHERE NOT EXISTS (
        SELECT 1
          FROM pg_constraint k
          JOIN pg_attribute a ON a.attrelid = k.conrelid AND a.attnum = k.conkey[1]
         WHERE k.conrelid = to_regclass('public.' || t.tbl)
           AND k.contype = 'p'
           AND array_length(k.conkey, 1) = 1
           AND a.attname = t.col
           AND a.atttypid = 'uuid'::regtype
    );
    IF v_missing IS NOT NULL THEN
        RAISE EXCEPTION '238: expected a single-column uuid primary key on %', v_missing;
    END IF;
END $$;

-- ── search_assessments ──────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS public.search_assessments (
    item_id             uuid        PRIMARY KEY REFERENCES public.workspace_items(item_id) ON DELETE CASCADE,
    conversation_id     uuid        NOT NULL REFERENCES public.conversations(conversation_id) ON DELETE CASCADE,
    user_id             uuid        NOT NULL REFERENCES public.users(user_id) ON DELETE CASCADE,
    mode                text        NOT NULL,                       -- 'search' | 'merge'
    source_items        jsonb       NOT NULL DEFAULT '[]'::jsonb,   -- merge: the searches' report ids, plan order
    prompt_version      text        NOT NULL,                       -- 'assessor-v1' …
    model               text,
    request             jsonb       NOT NULL DEFAULT '{}'::jsonb,   -- {score, lean, finding, missing, closes_with, search_hint}
    threads             jsonb       NOT NULL DEFAULT '[]'::jsonb,   -- [{thread, score, lean, finding, missing, closes_with, search_hint}]
    questions           jsonb       NOT NULL DEFAULT '[]'::jsonb,   -- [{text, kind, thread, options, asked_by, status}]
    dropped_questions   jsonb       NOT NULL DEFAULT '[]'::jsonb,   -- merge only: [{asked_by, text, reason, answered_by}]
    duration_ms         integer     NOT NULL DEFAULT 0,
    created_at          timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT search_assessments_mode_chk CHECK (mode IN ('search', 'merge')),
    CONSTRAINT search_assessments_json_chk CHECK (
        jsonb_typeof(source_items) = 'array'
        AND jsonb_typeof(request) = 'object'
        AND jsonb_typeof(threads) = 'array'
        AND jsonb_typeof(questions) = 'array'
        AND jsonb_typeof(dropped_questions) = 'array'
    )
);

-- ── conversation_threads ────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS public.conversation_threads (
    id                  uuid        PRIMARY KEY DEFAULT gen_random_uuid(),
    conversation_id     uuid        NOT NULL REFERENCES public.conversations(conversation_id) ON DELETE CASCADE,
    user_id             uuid        NOT NULL REFERENCES public.users(user_id) ON DELETE CASCADE,
    map_id              uuid        NOT NULL,                       -- attachment_angle_maps.map_id — NO FK (survives a replace)
    angle_seq           integer     NOT NULL,                       -- attachment_angles.seq
    title               text        NOT NULL DEFAULT '',            -- copied, survives a map replace
    score               smallint    NOT NULL DEFAULT 1,
    lean                text        NOT NULL DEFAULT 'unclear',
    finding             text        NOT NULL DEFAULT '',
    missing             text        NOT NULL DEFAULT '',
    closes_with         text        NOT NULL DEFAULT 'search',
    search_hint         text        NOT NULL DEFAULT '',
    source              text        NOT NULL DEFAULT 'assessor',    -- assessor | assessor_merge
    last_item_id        uuid,                                       -- the report / merged item that last moved it (no FK: history)
    history             jsonb       NOT NULL DEFAULT '[]'::jsonb,   -- last 10: [{score, lean, source, item_id, at}]
    retired_at          timestamptz,
    created_at          timestamptz NOT NULL DEFAULT now(),
    updated_at          timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT conversation_threads_key UNIQUE (conversation_id, map_id, angle_seq),
    CONSTRAINT conversation_threads_score_chk CHECK (score BETWEEN 1 AND 5),
    CONSTRAINT conversation_threads_seq_chk CHECK (angle_seq >= 1),
    CONSTRAINT conversation_threads_lean_chk CHECK (lean IN ('for', 'against', 'mixed', 'unclear')),
    CONSTRAINT conversation_threads_closes_chk CHECK (closes_with IN ('search', 'exact_text', 'user', 'nothing')),
    CONSTRAINT conversation_threads_history_chk CHECK (jsonb_typeof(history) = 'array')
);

-- ── conversation_questions ──────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS public.conversation_questions (
    question_id         uuid        PRIMARY KEY DEFAULT gen_random_uuid(),  -- the runner sends its own uuid4
    conversation_id     uuid        NOT NULL REFERENCES public.conversations(conversation_id) ON DELETE CASCADE,
    user_id             uuid        NOT NULL REFERENCES public.users(user_id) ON DELETE CASCADE,
    message_id          uuid        REFERENCES public.messages(message_id) ON DELETE SET NULL,          -- the assistant reply that asked it
    assessment_item_id  uuid,                                       -- the report / merged item it came from (no FK: history)
    text                text        NOT NULL,
    why_open            text        NOT NULL DEFAULT '',            -- never shown to the user
    kind                text        NOT NULL,                       -- fact | ocr | fork | priority | document
    priority            smallint    NOT NULL,                       -- 3 حاسم | 2 مهم (1 dropped by code, D26)
    thread              text,                                       -- 'T2', 'request', or NULL (priority question)
    options             jsonb       NOT NULL DEFAULT '[]'::jsonb,   -- [{label, description}], 0–3
    document            text        NOT NULL DEFAULT '',            -- kind document: the paper asked for
    seq                 smallint    NOT NULL DEFAULT 1,             -- order under its reply, from 1
    status              text        NOT NULL DEFAULT 'open',        -- open | pending | answered | closed
    answer              jsonb,                                      -- {choice, text, document_ids}
    answer_message_id   uuid        REFERENCES public.messages(message_id) ON DELETE SET NULL,          -- the user message that answered it
    closed_by           text,                                       -- 'search:<item_id>' | 'merge:<item_id>' (D34)
    created_at          timestamptz NOT NULL DEFAULT now(),
    updated_at          timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT conversation_questions_kind_chk CHECK (kind IN ('fact', 'ocr', 'fork', 'priority', 'document')),
    CONSTRAINT conversation_questions_priority_chk CHECK (priority BETWEEN 2 AND 3),
    -- CASE, not AND: jsonb_array_length() raises on a non-array and AND does not
    -- guarantee evaluation order.
    CONSTRAINT conversation_questions_options_chk CHECK (
        CASE WHEN jsonb_typeof(options) = 'array' THEN jsonb_array_length(options) <= 3 ELSE false END
    ),
    CONSTRAINT conversation_questions_seq_chk CHECK (seq >= 1),
    CONSTRAINT conversation_questions_status_chk CHECK (status IN ('open', 'pending', 'answered', 'closed')),
    CONSTRAINT conversation_questions_answer_chk CHECK (answer IS NULL OR jsonb_typeof(answer) = 'object')
);

-- ── indexes ─────────────────────────────────────────────────────────────────
-- Reads: a conversation's assessments (newest first), its live threads, and its
-- questions by status (the sheet / pill, and the assessor's look-before-you-ask).
-- user_id carries the FK cascade: index it so an account purge does not scan.
-- message_id / answer_message_id carry ON DELETE SET NULL: index them so a
-- message delete (incl. a conversation delete cascading to its messages) does
-- not scan the table per message.
CREATE INDEX IF NOT EXISTS search_assessments_conversation_idx
    ON public.search_assessments (conversation_id, created_at DESC);
CREATE INDEX IF NOT EXISTS search_assessments_user_id_idx
    ON public.search_assessments (user_id);
CREATE INDEX IF NOT EXISTS conversation_threads_user_id_idx
    ON public.conversation_threads (user_id);
-- (conversation_id, map_id, angle_seq) is covered by the UNIQUE constraint's index.
CREATE INDEX IF NOT EXISTS conversation_questions_conversation_status_idx
    ON public.conversation_questions (conversation_id, status);
CREATE INDEX IF NOT EXISTS conversation_questions_message_id_idx
    ON public.conversation_questions (message_id);
CREATE INDEX IF NOT EXISTS conversation_questions_user_id_idx
    ON public.conversation_questions (user_id);
CREATE INDEX IF NOT EXISTS conversation_questions_answer_message_id_idx
    ON public.conversation_questions (answer_message_id)
    WHERE answer_message_id IS NOT NULL;

-- ── triggers ────────────────────────────────────────────────────────────────
-- CREATE OR REPLACE TRIGGER (not DROP + CREATE): DROP TRIGGER takes ACCESS
-- EXCLUSIVE on the table even when the trigger does not exist (221 pattern).
CREATE OR REPLACE TRIGGER trg_conversation_questions_updated_at
    BEFORE UPDATE ON public.conversation_questions
    FOR EACH ROW EXECUTE FUNCTION public.update_updated_at();

-- ── RLS + grants ────────────────────────────────────────────────────────────
ALTER TABLE public.search_assessments     ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.conversation_threads   ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.conversation_questions ENABLE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS search_assessments_select_own ON public.search_assessments;
CREATE POLICY search_assessments_select_own ON public.search_assessments FOR SELECT
    USING (user_id = (SELECT u.user_id FROM users u WHERE u.auth_id = (SELECT auth.uid())));

DROP POLICY IF EXISTS conversation_threads_select_own ON public.conversation_threads;
CREATE POLICY conversation_threads_select_own ON public.conversation_threads FOR SELECT
    USING (user_id = (SELECT u.user_id FROM users u WHERE u.auth_id = (SELECT auth.uid())));

DROP POLICY IF EXISTS conversation_questions_select_own ON public.conversation_questions;
CREATE POLICY conversation_questions_select_own ON public.conversation_questions FOR SELECT
    USING (user_id = (SELECT u.user_id FROM users u WHERE u.auth_id = (SELECT auth.uid())));

REVOKE ALL ON TABLE public.search_assessments     FROM anon, authenticated;
REVOKE ALL ON TABLE public.conversation_threads   FROM anon, authenticated;
REVOKE ALL ON TABLE public.conversation_questions FROM anon, authenticated;
-- service_role bypasses RLS but still needs table privileges (default privileges
-- normally grant them; stated explicitly, as in 228).
GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE public.search_assessments     TO service_role;
GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE public.conversation_threads   TO service_role;
GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE public.conversation_questions TO service_role;

COMMENT ON TABLE public.search_assessments IS
    'Search assessor (plan search_assessor_threads.md): one assessment per deep-search report (mode search) or «بحث شامل» merged item (mode merge). questions = the assessor''s raw output (review + merge input); the questions put to the user live in conversation_questions. service_role only.';
COMMENT ON TABLE public.conversation_threads IS
    'Search assessor: one row per thread (angle) per conversation — score 1–5, lean, what would close it. service_role only.';
COMMENT ON TABLE public.conversation_questions IS
    'Follow-up questions actually put to the user under a deep-search reply (plan search_assessor_threads.md §15, «أسئلة المتابعة» sheet): ordinary searches and «بحث شامل» merges, never a «بحث شامل» child search. Priority 3/2 only. status open → answered | pending | closed. Stored real. Written by the assessor and the backend as service_role; RLS on, owner SELECT policy, no client grants.';
COMMENT ON COLUMN public.conversation_questions.message_id IS
    'The assistant reply that asked it. SET NULL if the message is deleted.';
COMMENT ON COLUMN public.conversation_questions.assessment_item_id IS
    'The report (search) or merged item (merge) whose assessment produced it — search_assessments.item_id. No FK on purpose: history survives the item.';
COMMENT ON COLUMN public.conversation_questions.why_open IS
    'Why the request, report, memory and file summaries do not already answer it. Review only, never shown to the user.';
COMMENT ON COLUMN public.conversation_questions.thread IS
    'A thread id (T2), ''request'' for the user''s request, or NULL for a priority question.';
COMMENT ON COLUMN public.conversation_questions.options IS
    '[{label, description}], at most 3. Empty for kinds fact and document (the sheet opens «أخرى» / «إرفاق ملف»).';
COMMENT ON COLUMN public.conversation_questions.status IS
    'open (shown, not yet acted on) → answered (the user answered) | pending (skipped, or ignored by a new message — «الأسئلة المعلقة») | closed (a later search or merge answered it; see closed_by).';
COMMENT ON COLUMN public.conversation_questions.answer IS
    'The user''s answer: {choice, text, document_ids}. NULL until answered.';
COMMENT ON COLUMN public.conversation_questions.answer_message_id IS
    'The user message that carried the answer. SET NULL if the message is deleted.';
COMMENT ON COLUMN public.conversation_questions.closed_by IS
    '''search:<item_id>'' or ''merge:<item_id>'' — the assessment that found the answer (D34). NULL unless status = closed.';

-- ── verify ──────────────────────────────────────────────────────────────────
DO $$
DECLARE
    v_rls   int;
    v_cols  int;
    v_open  text;
BEGIN
    SELECT count(*) INTO v_rls
    FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
    WHERE n.nspname = 'public'
      AND c.relname IN ('search_assessments', 'conversation_threads', 'conversation_questions')
      AND c.relrowsecurity;
    IF v_rls <> 3 THEN
        RAISE EXCEPTION '238: RLS not enabled on all three tables (% of 3)', v_rls;
    END IF;

    -- CREATE TABLE IF NOT EXISTS skips silently over a drifted table: check shape.
    SELECT count(*) INTO v_cols
    FROM information_schema.columns
    WHERE table_schema = 'public'
      AND table_name = 'conversation_questions'
      AND column_name IN ('question_id', 'conversation_id', 'user_id', 'message_id',
                          'assessment_item_id', 'text', 'why_open', 'kind', 'priority',
                          'thread', 'options', 'document', 'seq', 'status', 'answer',
                          'answer_message_id', 'closed_by', 'created_at', 'updated_at');
    IF v_cols <> 19 THEN
        RAISE EXCEPTION '238: conversation_questions has % of the 19 expected columns', v_cols;
    END IF;

    IF NOT EXISTS (
        SELECT 1 FROM pg_trigger
         WHERE tgrelid = 'public.conversation_questions'::regclass
           AND tgname = 'trg_conversation_questions_updated_at'
           AND NOT tgisinternal
    ) THEN
        RAISE EXCEPTION '238: trg_conversation_questions_updated_at missing';
    END IF;

    SELECT string_agg(r.role || ' on ' || t.tbl, ', ') INTO v_open
    FROM (VALUES ('anon'), ('authenticated')) AS r(role)
    CROSS JOIN (VALUES ('public.search_assessments'),
                       ('public.conversation_threads'),
                       ('public.conversation_questions')) AS t(tbl)
    WHERE has_table_privilege(r.role, t.tbl, 'SELECT, INSERT, UPDATE, DELETE');
    IF v_open IS NOT NULL THEN
        RAISE EXCEPTION '238: client role still has table privileges: %', v_open;
    END IF;

    RAISE NOTICE '238 OK';
END $$;

COMMIT;
