-- 250_search_exclude_draft_regulations.sql
--
-- Owner 2026-12-15: take «استطلاع» drafts out of deep search until we decide how to handle them.
-- Drafts = regulation_v2.regulations.status_class IN
--   ('consultation_ended', 'under_consultation', 'in_progress')  -- 986 regulations, ~41.6k of 167.7k topic rows.
-- Before this, nothing filtered or labelled them: in the 14 days to 12-15, 683 draft results reached the
-- aggregator in 193 of 411 searches and 147 of 410 reports cited one
-- (agents_reports/draft_regs_aggregator/investigation_2026-12-15.md).
--
-- Change vs 201_search_topics_per_chunk.sql (same signature, same callers):
--   1. regulation + appendix branches drop draft regulations (NULL status kept).
--   2. those two branches scan 2x the window (default 60 -> 120 nearest topics), because the status
--      filter runs after the HNSW LIMIT: near draft-heavy topics a 60 window left only 11-22 in-force
--      chunks of the 25 asked for; 120 gave 31-60 on the same samples. ef_search follows the scan size.
--   Circular/service branch unchanged.
--
-- Rollback: re-apply shared/db/migrations/201_search_topics_per_chunk.sql (CREATE OR REPLACE, same signature).

CREATE OR REPLACE FUNCTION public.search_topics_per_chunk(
    p_query_embedding vector,
    p_per_type integer DEFAULT 25,
    p_sectors text[] DEFAULT NULL::text[],
    p_window integer DEFAULT 60
)
RETURNS TABLE(source_type text, topic_id uuid, topic_text text, score real, source_ref text,
              source_id uuid, doc_ref text, doc_id uuid, title text, sectors text[], entity_ref text)
LANGUAGE plpgsql
STABLE
AS $function$
DECLARE
    v_per_type INT;
    v_window   INT;
    v_scan     INT;
    v_ef       INT;
BEGIN
    v_per_type := GREATEST(1, COALESCE(p_per_type, 25));
    v_window   := GREATEST(1, COALESCE(p_window, 60));
    v_scan     := LEAST(500, v_window * 2);
    v_ef       := LEAST(1000, GREATEST(80, v_scan * 2));
    PERFORM set_config('hnsw.ef_search', v_ef::text, true);

    RETURN QUERY

    (
        SELECT d.source_type, d.topic_id, d.topic_text, d.score, d.source_ref,
               d.source_id, d.doc_ref, d.doc_id, d.title, d.sectors, d.entity_ref
        FROM (
            SELECT DISTINCT ON (h.source_id)
                   h.source_type, h.id AS topic_id, h.topic_text, h.score,
                   h.source_ref, h.source_id, h.doc_ref, h.doc_id,
                   c.title, r.sectors, r.entity_ref
            FROM (
                SELECT st.id, st.source_type, st.source_ref, st.source_id,
                       st.doc_ref, st.doc_id, st.topic_text,
                       (1 - (st.topic_embedding <=> p_query_embedding))::REAL AS score
                FROM public.search_topics st
                WHERE st.source_type = 'regulation'
                  AND st.topic_embedding IS NOT NULL
                ORDER BY st.topic_embedding <=> p_query_embedding
                LIMIT v_scan
            ) h
            JOIN regulation_v2.chunks      c ON c.id = h.source_id
            JOIN regulation_v2.regulations r ON r.id = h.doc_id
            WHERE (p_sectors IS NULL OR r.sectors && p_sectors)
              AND (r.status_class IS NULL
                   OR r.status_class NOT IN ('consultation_ended', 'under_consultation', 'in_progress'))
            ORDER BY h.source_id, h.score DESC
        ) d
        ORDER BY d.score DESC
        LIMIT v_per_type
    )

    UNION ALL

    (
        SELECT d.source_type, d.topic_id, d.topic_text, d.score, d.source_ref,
               d.source_id, d.doc_ref, d.doc_id, d.title, d.sectors, d.entity_ref
        FROM (
            SELECT DISTINCT ON (h.source_id)
                   h.source_type, h.id AS topic_id, h.topic_text, h.score,
                   h.source_ref, h.source_id, h.doc_ref, h.doc_id,
                   c.title, r.sectors, r.entity_ref
            FROM (
                SELECT st.id, st.source_type, st.source_ref, st.source_id,
                       st.doc_ref, st.doc_id, st.topic_text,
                       (1 - (st.topic_embedding <=> p_query_embedding))::REAL AS score
                FROM public.search_topics st
                WHERE st.source_type = 'appendix'
                  AND st.topic_embedding IS NOT NULL
                ORDER BY st.topic_embedding <=> p_query_embedding
                LIMIT v_scan
            ) h
            JOIN regulation_v2.chunks      c ON c.id = h.source_id
            JOIN regulation_v2.regulations r ON r.id = h.doc_id
            WHERE (p_sectors IS NULL OR r.sectors && p_sectors)
              AND (r.status_class IS NULL
                   OR r.status_class NOT IN ('consultation_ended', 'under_consultation', 'in_progress'))
            ORDER BY h.source_id, h.score DESC
        ) d
        ORDER BY d.score DESC
        LIMIT v_per_type
    )

    UNION ALL

    (
        SELECT t.source_type, t.topic_id, t.topic_text, t.score, t.source_ref,
               t.source_id, t.doc_ref, t.doc_id, t.title, t.sectors, t.entity_ref
        FROM public.search_topics(
            p_query_embedding, ARRAY['circular', 'service'], 15,
            p_sectors, NULL::text, 4
        ) t
    )

    ORDER BY 4 DESC;
END;
$function$;
