# What every agent knows: conversation memory, thread scores, assessor results

Owner, 2026-12-24. Branch `feat/memory-and-threads-context`, from master `1e069af`.
Flag `SHARED_CONTEXT_ENABLED` / `SHARED_CONTEXT_USERS`, off by default. No migration.

## Decisions

- **D1 (owner).** The conversation memory is for ALL agents except the rerankers. This
  replaces "except rerankers and Layer 4" (`conversation_memory.md` D2).
- **D2 (owner).** The thread scores and the assessor's results go to the router and to
  both planners. The search planner has them already.
- **D3 (owner).** The list of sources earlier reports cited (`<cited_refs>`) stays with
  the search planner only.
- **D4 (owner, 2026-12-25).** The file summary and the file threads get the memory too
  («the thread and summary is important, keep the memory for them»). Only
  `attachment_segmenter` stays without it: it only cuts the text.
- **D5 (build).** A summary and a map stay with the FILE and «الملفات» carries them into
  other conversations, whole (owner, 2026-11-27). The carry is unchanged. Instead, each
  note lets the memory say whose side the user is on and what they want, and keeps facts
  and names that only the memory holds out of what is stored.

## Who has the memory

| Agent | Before | Now (flag on) |
|---|---|---|
| Router, search planner, writer planner, writer, editor, responder | yes | yes |
| Sector picker, both expanders, aggregator, «بحث شامل» merger, search assessor | yes | yes |
| Simple search (searcher, compliance, synthesizer, responder) | yes | yes |
| `artifact_analyzer` | no | **yes** |
| `completion_search` | no | **yes**, when a planner calls it (not for the citations of an uploaded file) |
| `attachment_agent` | no | **yes** |
| `convo_compactor` | no | **yes** |
| `artifact_summarizer` (files and reports) | no | **yes** (D4, D5) |
| `angle_mapper` | the user's last 20 messages, 4,000 characters | **yes**, after the documents (D4, D5) |
| `attachment_segmenter` | no | no (D4) |
| Rerankers | no | no (D1) |
| `extended_planner` | no | no: the one planner replaced it for every user |
| `style_profiler`, `template_ingester`, `anon_ask` | no | no: no conversation behind them |

Each new reader prints one short note under the block, so the block's rules meet its job
(`agents/utils/shared_context.py`). A quote is still checked against reports, sources and
files only, never the memory. Completion search still decides by the request alone.

## `<open_points>` for the router and the writer planner

The block the search planner reads, same numbers and text (`supplementary/open_points.py`):
`T` = a thread with its score, `R` = what a report answered. Up to 40 threads, last 5 reports.

- Router: last section of its instructions, so the cached prefix before it holds. It
  informs; it never decides the route.
- Writer planner: `writer_lead` only, on a fresh turn and on a resumed one.

Measured on the 60 most recent conversations: 41 have the block, about 470 tokens
typical, 2.3k at the 90th percentile, 3.3k at most, plus a note of ~280 (router) or ~200
(writer) tokens.

## Load time

The block is loaded before the router replies, so its time is added to the reply.

- `conversation_maps` loaded one map after another, about a dozen small reads each.
  `group_by_map` now asks for all files at once, skips those with no map, and separate
  maps load side by side (4 at most). **This part is NOT behind the flag**: the search
  planner and the assessor use the same function. Same maps on 21 of 21 real
  conversations with files; from the owner's PC: typical 2.9 s to 2.6 s, slowest
  35 s to 8 s. Not measured on the server.
- The router waits 4 s at most, the writer planner 15 s. Past that the turn goes on
  without the block. The text is encoded only after the timed read, so a read we gave up
  on never touches the turn's masking codec.
- A conversation with no file and no report reads nothing.

## Trial on the real models (invented case, 2026-12-24)

- Router, 7 messages x 3 runs, off and on: same route for 6 of 7. «وش باقي ما انحسم في
  قضيتي؟» went from a check of earlier reports to a direct answer from the points. No
  thread id or score appeared in any reply to the user.
- Analyzer, 3 runs each: off, it asked for the ruling's date and court; on, it used the
  ones in the memory and asked nothing.
- Writer planner, 2 runs each: on, the plan says no matching ruling was found and the
  argument will not be presented as settled case law.

Second round (2026-12-25), same model as live, invented contract and memory:

- Threads: without the memory, no side in 3 of 3 and the angles were split between owner
  and contractor. With it, the right side in 7 of 7, every angle for the client, and no
  fact or name from the memory in an angle.
- File summary: the first note let the client's name into the stored summary in 2 of 3
  runs. The note now comes after the document and ends with a check on names: 0 of 12.
  A value the user corrected is used in 4 of 4 (one run also mentioned the old one).
- Report summary: the first note added gaps the report was never asked about (3 of 3);
  the final one 0 of 4.
- Attachment agent: without the memory it asked which side the client is; with it, it
  answered (2 of 2). Compactor and completion search: no harm, results alike.

Known effect: a map whose side is now clear holds the angles of that side only. Opened from
«الملفات» in a matter where the user acts for the OTHER side, it still carries whole.

## Rollout (each step needs the owner's OK)

1. Commit, push in a quiet window (a push restarts the backend and kills running searches).
2. Flag on for the test account; check one follow-up, one writing request, one file question.
3. Everyone: empty `SHARED_CONTEXT_USERS`. Rollback: `SHARED_CONTEXT_ENABLED=false`.
