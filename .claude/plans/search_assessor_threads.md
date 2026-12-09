# Search assessor + conversation threads («تتبّع الخيوط»)

**Status:** PHASE 1 BUILT 2026-12-01 — worktree `C:\Programming\LUNA_AI_search_assessor`, branch `feat/search-assessor` off master 3d861f3, UNCOMMITTED. Migration 238 written, NOT applied. Flag off, nothing deployed. See §14.
**Owner decisions:** D1–D19 (§2). Claude's proposals not yet confirmed are marked **[P]**; open questions in §12.
**v1 scope (D10):** threads + follow-up questions. Sub-queries are a later phase (§6.5).
**Two modes (D11, D15):** `search` mode — the same for every deep search, ordinary or inside a «بحث شامل»; `merge` mode — one extra step after the «بحث شامل» merger. Same agent, same output fields.
**No consumer yet (D19):** phase 1 writes assessments and thread rows; no agent reads them.
**Phase 3 PLANNED 2026-12-09 (§15):** the responder stops asking; the assessor's questions appear under each deep-search reply in a sliding sheet («أخرى» + «تخطي»), skipped ones in «الأسئلة المعلقة»; new table `conversation_questions`. Decisions D20–D35.

---

## 1. Why

The owner's notes (2026-11-30) ask for three things after a search:
- The writer planner offers the strengths and weaknesses, suggests one focus, and the user picks.
- The router sends a thread that was never searched into search.
- The router asks the user about threads only the user can settle, such as a possible OCR misread.

All three need something that does not exist today: **a record, per conversation, of each thread and how settled it is**, and **a record, per search, of what that search settled and what it left open.**

What master has today:

| Fact | Where |
|---|---|
| Threads (angles) are stored per message group, with **no status** | `attachment_angles` (`map_id`, `seq`, kind, strength, side, title, argument, legal_question, weakness, ocr_suspect, sections), migration 228 |
| The «بحث شامل» merger scores each angle (`supported / answered / open / against / not_researched`) and settles contradictions, but **only the web reads the scores** | merged item `metadata.angle_status`, `metadata.resolved` (`extended_merger/publisher.py`) |
| The report's gaps are saved at publish | `workspace_items.metadata.gaps` (`agent_search/publisher.py:109`) |
| Every sub-query already carries the reranker's verdict and counts (for the later phase) | `retrieval_artifacts.ura_json.sub_queries[]`: `index, query, rationale, domain, sufficient, kept_count, raw_kept_count, dropped_count, summary_note` (`ura/merger.py:240`); results carry `appears_in_sub_queries` (`ura/schema.py:343`) |
| Not recorded anywhere | how settled each thread is, which threads a report touched, and **what to ask the user next** |

---

## 2. Owner decisions

2026-11-30:
- **D1** — Threads are tracked **per conversation**, with a status. The angle mapper creates them as not searched. Searches update them. Threads still unsearched stay tracked through the conversation.
- **D2** — **Searched ≠ solved.** Each thread gets a 5-degree score.
- **D3** — The scale (the owner found "partly answered" too broad, so it is split by what is missing):

  | Score | Arabic | Meaning | Usual next step |
  |---|---|---|---|
  | 1 | لم يُبحث | Not searched yet | a search |
  | 2 | بُحث ولم يوجد ما يجيب | Searched; no source speaks to it | usually nothing (a real weakness) |
  | 3 | قاعدة عامة فقط | The general law is found, but no article or ruling applies it to our facts | البحث التكميلي aimed at our facts |
  | 4 | مُجاب مع أمر واحد غير مؤكد | The answer fits our facts but rests on one item we do not hold: a fact only the user knows, a possible OCR misread, or an exact text | the user, or the completion search helper |
  | 5 | محسوم | Clear sources, nothing missing | nothing |

- **D4** — **Lean** is separate from the score: for us / against us / mixed / unclear. "Settled against the client" = score 5 + lean against.
- **D5** — **What would close it** is its own field: `search` (البحث التكميلي) / `exact_text` (the completion search helper) / `user` / `nothing`.
- **D6** — A **new dedicated agent**: the **search assessor**. It is not the aggregator (that would mean grading its own work, and it is the heaviest agent) and not the conversation memory agent (that agent reads no reports).
- **D7** — It reads the report **without the references**.
- **D8** — **Each deep search gets its own assessment.** The thread scores are rolled up from it.
- **D9** — The assessor drafts **follow-up questions for the user**, to guide the follow-up search.
- **D10** — **Priority: threads and follow-up questions first.** The sub-query part (satisfied? decisive?) comes later (§6.5).

2026-12-01:
- **D11** — **A merge mode** for «بحث شامل»: it unifies the searches into one assessment and **assesses each thread**.
- **D12** — **Each search asks up to 5 questions.**
- **D13** — **Merge mode's job for questions:** merge the ones that mean the same thing, and drop the ones **answered by another search or by the merger itself**. Ceiling = **number of searches × 4**.
- **D14** — **Timing:** `search` mode runs **the moment each search's report (aggregator → WI) is published**, each search on its own.
- **D15** — **No difference** between the assessment of an ordinary deep search and of a deep search inside a «بحث شامل»: same input, same output, same writes. **The only difference is one extra step**: the merge assessment after the merger.
- **D16** — Merge mode reads **the merger's full answer** and **each search's assessment** — not the deep-search reports.
- **D17** — The merge assessment is invoked **only when every search assessment finished OK and the merger finished** (whichever comes last).
- **D18** — **Billing is on the user**, like every other agent.
- **D19** — **No agent uses the assessor's answers yet.** Phase 1 only writes them; consumers come in later phases (§10). *(Claude's reading of «we will not [use] the search assessor yet» — confirm.)*

---

## 3. Who does what

| Agent | Layer · Tier | Writes | Reads |
|---|---|---|---|
| Angle mapper (exists) | Layer 4 · — | nothing new: its angles ARE the threads. A thread with no row is at score 1 (built 12-01: rows are created by the assessor the first time it scores a thread — the live mapper is untouched) | — |
| **Search assessor, `search` mode (new)** | **Layer 4 Memory · tier_2** (slot `search_assessor`) | one assessment per deep-search report (ordinary or inside a «بحث شامل»); the scores of the threads that report touched | the report, its gaps, the threads, file summaries, conversation memory, open questions |
| **Search assessor, `merge` mode (new)** | same agent and slot | one assessment for the whole «بحث شامل»; the score of **every** thread of the map | the merger's full answer, its thread scores and settled contradictions, each search's assessment, the threads, file summaries, memory, open questions |
| «بحث شامل» merger (exists) | Layer 3 · tier_1 | nothing new; its answer is merge mode's input | — |
| Router, writer planner (later phases) | Layer 1 / Layer 2 | — | nothing in phase 1 (D19) |
| Attachment agent (exists) | — | a re-analysis replaces the map, so the scores must be carried over (§8.3) | — |

---

## 4. When the assessor runs (D14, D15, D17)

| Event | Mode | Writes thread rows? |
|---|---|---|
| Any deep-search report is published — ordinary, or one search inside a «بحث شامل» (each on its own, without waiting for the others) | `search` | yes, the threads that report touched |
| **Every** search assessment of the «بحث شامل» finished OK **and** the merger finished — whichever comes last | `merge` | yes, **every** thread of the map (overwrites the searches' scores) |
| The merger failed or ran out of time (reports-only path) | no merge assessment | — the searches' scores stand |
| A search assessment failed | one retry; if it still fails, **no merge assessment** [P] (Q6) | — the other searches' scores stand |

- All runs are background tasks scheduled like `schedule_memory_writer` (`agents/orchestrator.py:3274`). **Nothing delays the reply.**
- **Waiting for "all":** a search assessment takes ≈ 30 s and the merger 2–5 min, so the merger is normally last. The wait has a ceiling (10 min) [P], because a hung model call has outlived `wait_for` before (angle map, 11-23).
- **Scope [P]:** every deep search. Without threads, `search` mode still assesses the user's request (`request`) and drafts the questions; `threads` comes back empty.
- **Not in v1:** simple search; writer outputs; sub-queries.
- **A user's answer alone does not move a thread in v1 [P].** A thread moves when the next search runs with that fact (the conversation memory carries it). See Q3.
- **Cost (billed to the user, D18):** one tier_2 call per search ≈ $0.002–0.003, one merge call ≈ $0.004 → a 3-search «بحث شامل» ≈ $0.012 (≈ 1.2 points at 100 points/$).

---

## 5. Input (built by code)

All text is encoded with the turn's PDPL codec, like every other agent. Questions are decoded only for display.

### 5.1 `search` mode — identical for every deep search (D15)

```
<request>           the request as this search's planner received it (verbatim), + the planner's brief if any
<threads>           only when the conversation has threads:
                    T1… → title · kind (يقوّي/يطعن/يجب الرد) · side · legal_question · weakness · ocr_suspect
                          · current score + lean (so it sees what an earlier search already settled)
<report>            the report's title + content_md, with the reference list and the [n] marks removed
<gaps>              metadata.gaps of the report
<file_summaries>    the summarizer's summary of each attached file (so it never asks what the file says)
<memory>            the conversation memory (so it never asks what the user already said)
<open_questions>    questions from earlier assessments still open (so it does not ask them twice)
```

### 5.2 `merge` mode (D16)

```
<request>           the user's request that started the «بحث شامل»
<threads>           EVERY thread of the map, with current score + lean; left-out ones carry the planner's reason
<merged_answer>     the merger's full answer (content_md), reference list and [n] marks removed
<merger_scores>     metadata.angle_status (per thread: supported / answered / open / against / not_researched + note)
<settled>           metadata.resolved (the contradictions the merger settled)
<assessments>       each search's assessment, labelled by its search (S1 = WI-3 «title» …):
                    its request, threads and questions — NOT the deep-search reports
<file_summaries>, <memory>, <open_questions>   as in search mode
```

---

## 6. Output — what the agent returns (same fields in both modes)

### 6.1 Schema (v1)

```jsonc
{
  // The request for THIS search (merge mode: the request that started the «بحث شامل»),
  // scored like a thread (2–5: it was searched). Needed because a request often matches
  // no thread, and a conversation with no file has no threads at all.
  "request": {
    "score": 3,
    "lean": "for",                       // for | against | mixed | unclear
    "finding": "مدة الاعتراض ثلاثون يوماً من التبليغ",
    "missing": "هل يبدأ الحساب من التبليغ عبر ناجز",
    "closes_with": "search",             // search | exact_text | user | nothing
    "search_hint": "أحكام ديوان المظالم في احتساب المدة من التبليغ الإلكتروني"
  },

  // search mode: only the threads this report dealt with (the others keep their score).
  // merge mode: EVERY thread of the map, each exactly once.
  "threads": [
    {
      "thread": "T2",
      "score": 4,                         // 2–5 (search mode) · 1–5 (merge mode: 1 = left out / not searched)
      "lean": "for",
      "finding": "التأخير في التسليم يُسقط حق المورد في الغرامة بنص العقد والنظام",
      "missing": "تاريخ استلام إشعار التأخير",       // "" when score = 5
      "closes_with": "user",
      "search_hint": ""                   // only when closes_with = search
    }
  ],

  // search mode: at most 5 (D12). merge mode: at most (number of searches × 4) (D13).
  // Most useful first. Only a question whose answer changes the next search or the writing.
  "questions": [
    {
      "text": "متى وصلكم إشعار التأخير من المورد؟",
      "kind": "fact",                     // fact | ocr | fork | priority
      "priority": 2,                      // 3 حاسم (changes the request's outcome) · 2 مهم (moves a thread / the next search) · 1 تكميلي — assessor-v3, code sorts by it before the cap
      "thread": "T2",                     // or "request" for the user's request, or null for priority
      "options": [],                      // optional 2–4 short choices (fork / ocr / priority)
      "asked_by": ["S1", "S3"]            // merge mode only: the searches that asked it
    }
  ],

  // merge mode only: what it removed, kept for our review — no agent reads it
  "dropped_questions": [
    { "asked_by": "S2", "text": "…", "reason": "answered",  // answered | duplicate
      "answered_by": "S1" }                                 // the search that answered it, or "merger"
  ]
}
```

### 6.2 Field rules (both modes, in the prompt)

- `finding` — what was established for this thread, one line, no citations. This is what the writer planner will read as a strength or a weakness. Empty only at score 1–2.
- `missing` — the one thing that keeps it from 5, in one line. `""` at score 5.
- `score` follows the scale in D3 exactly:
  - **3** = the rule is general and nothing applies it to our facts.
  - **4** = it applies to our facts but rests on one item we do not hold.
- `lean` is against the client's side as the map labels it. A thread of kind يجب الرد that was answered = `for`.
- `closes_with = user` only for a fact or a reading that only the user holds, never for the law. Every `user` thread should have a question, unless one is already open.
- Question kinds:
  - `fact` — a fact that decides which rule applies.
  - `ocr` — a doubtful reading, e.g. «المبلغ في البند 4: 43,700 أم 48,700؟».
  - `fork` — two paths the report found; which fits.
  - `priority` — which open thread matters most now.
- Questions never ask what `<file_summaries>` or `<memory>` already say, and never ask the user about the law.
- Everything is in Arabic and short. `search_hint` names the missing point; it never rewords the user's request (no-restatement rule).

### 6.3 Merge-mode rules (D11, D13, D16)

- **Every thread, once.** Where two searches disagree on a thread, follow `<settled>`; where nothing settled it, take the lower score and say why in `finding` (`lean = mixed` when they point opposite ways).
- **`<merger_scores>` is a strong hint, not a rule.** The merger read every report in full; the assessor departs from its state only when the merged answer itself shows otherwise.
- **Questions:**
  - Merge the ones that mean the same thing into one, keeping every search in `asked_by`.
  - Drop a question when another search's findings or the merged answer already answer it (`dropped_questions`, `reason = answered`, `answered_by` = that search or `merger`).
  - Keep the rest, most useful first, up to searches × 4.
- **Left-out threads** stay at 1, with the planner's reason in `missing`.

### 6.4 Code checks (not the model)

| Check | Action |
|---|---|
| Only known thread ids; each at most once; score in range | validator, one retry, then drop the bad entries |
| Merge mode: every thread present | a missing thread keeps its current row (logged) |
| Score 5 with a non-empty `missing`, or below 5 with an empty one | validator retry; then keep the score, log it |
| `closes_with = search` with an empty `search_hint` | validator retry; then keep it, log it |
| Question count: search mode ≤ 5; merge mode ≤ searches × 4 | trim from the end |
| `thread` is a known id, `"request"` or null; `options` ≤ 4; `asked_by` only known searches | drop the bad field |
| A question whose text matches an open one from an earlier turn | drop |
| `item_id`, `conversation_id`, `user_id`, `mode`, `prompt_version`, `model`, tokens, cost, duration | runner + `llm_calls` ledger row `agent = search_assessor` (stat `mode`), billed to the user (D18) |

### 6.5 Later phase — sub-queries (D10)

Added later as one more field in `search` mode (sub-queries belong to each search), without changing the v1 fields:
- `sub_queries: [{ id, satisfied: yes|partly|no, importance: decisive|supporting|side, note }]`
- Code supplies kept, cited and the reranker's verdict from `ura_json`. Zero kept forces `no`.
- Code rewrites each `[n]` in the report to the sub-queries that found the source («… [S3،S5]»), so the model sees support without reference text.
- "Decisive" is measured against the request, not the answer: a failed sub-query never shows in the answer, yet a decisive one that failed is the biggest gap.
- It then feeds the البحث التكميلي: a narrow search aimed at the failed decisive sub-queries.

---

## 7. What moves a thread row

| Event | `conversation_threads` change |
|---|---|
| Angle map stored | nothing (a thread with no row = score 1); its row appears the first time an assessment scores it |
| Any deep search assessed (`search` mode) | each entry in `threads` overwrites score / lean / finding / missing / closes_with / search_hint, `source = assessor`, `last_item_id` = the report; the old values go to `history` |
| «بحث شامل» assessed (`merge` mode) | **every** thread overwritten, `source = assessor_merge`, `last_item_id` = the merged item |
| No merge assessment (merger failed, or a search assessment failed) | nothing more: the searches' scores stand |
| Thread not in `threads` (search mode) | unchanged |
| Map replaced by a re-analysis | carry-over (§8.3) |

**A score can go down** (a later report finds the opposite). That is allowed; `history` keeps the trail.

---

## 8. Storage (migration: next free number, ≥ 238 on master — re-check before writing)

### 8.1 `search_assessments` — one row per assessed item
`item_id` (PK, FK `workspace_items`: the report in `search` mode, the merged item in `merge` mode) · `conversation_id` · `user_id` · `mode` (`search` / `merge`) · `source_items jsonb` (merge mode: the searches' report ids, in plan order) · `prompt_version` · `model` · `request jsonb` · `threads jsonb` · `questions jsonb` · `dropped_questions jsonb` · tokens · `cost_usd` · `duration_ms` · `created_at`. RLS on, owner-only read. The later `sub_queries jsonb` column is added in its own phase.

**Question status** (for the later consumers): each question carries `status` — `open` / `asked` / `answered` / `merged`. A search's questions are `open`; when the merge assessment lands, that «بحث شامل»'s search questions become `merged` and only the merge assessment's questions are `open`.

### 8.2 `conversation_threads` — one row per thread per conversation
`id` · `conversation_id` · `user_id` · `map_id` · `angle_seq` · `title` (copied, so it survives a map replace) · `score smallint 1–5` · `lean` · `finding` · `missing` · `closes_with` · `search_hint` · `source` (mapper / assessor / assessor_merge) · `last_item_id` · `history jsonb` (last 10 moves) · `retired_at` · `created_at` · `updated_at`. UNIQUE (`conversation_id`, `map_id`, `angle_seq`). RLS on.

### 8.3 Re-analysis carry-over [P]
A re-analysis replaces the map, so new `map_id` and new `seq` values. Code carries a row over when the new angle clearly matches an old one (same title, or the attachment agent's edit log says it was reworded). Every other old row gets `retired_at`, and new angles start at 1.

---

## 9. (Removed 2026-12-01) Code mapping of the merger's states

Dropped: since every search writes its own thread scores (D15), a «بحث شامل» without a merge assessment keeps the searches' scores. No code mapping of the merger's states is needed.

---

## 10. Consumers (later phases — none in phase 1, D19)

- **Router** — sees the open threads (score ≤ 4) and the open questions, ranked. It asks the top one or two at a time, never the whole list. When the user asks to search more or to write, and a `user` question is open on the relevant thread, it asks that question first, once. If the user insists, it proceeds.
- **Router → search** — a thread at 1 or 3 can be sent to search with its card (argument, legal question, weakness, sections) plus its `missing` and `search_hint`, not just the user's words.
- **Writer planner** — reads the threads' score, lean and finding, lays out strengths (lean for) and weaknesses (lean against, or below 4), suggests one focus, and the user picks. It hands the writer the report that last moved that thread plus the merged answer.
- **البحث التكميلي** — a narrow search built from `missing` + `search_hint` (and, after §6.5, the failed decisive sub-queries). It needs its own plan.
- **Web** — optional later: the score on each thread card in «الخيوط».

---

## 11. Phases

| # | Scope | Ships to |
|---|---|---|
| 1 | Assessor package (`agents/memory/search_assessor/`: models, prompts for both modes, agent, runner, validators), slot, migration (§8.1 + §8.2), triggers (§4) incl. the wait-for-all, ledger (billed to the user). **Shadow:** writes rows, no agent reads them | test account (`SEARCH_ASSESSOR_ENABLED` + `_USERS`) |
| 2 | Offline review on ~20 real past reports with threads (ordinary + «بحث شامل»): are the scores right, are the findings true to the report, are the questions useful and not already answered by the file, did merge mode drop only questions that were really answered? Blind graders | — |
| 3 | **Follow-up questions under the reply (§15)** — sheet on web + mobile, «الأسئلة المعلقة», `conversation_questions`, responder stops asking | test account → widen |
| 3b | Router reads threads (not questions — the sheet asks them); re-analysis carry-over | test account → widen |
| 4 | Writer planner focus question | test account → widen |
| 5 | Sub-queries (§6.5) | test account |
| 6 | البحث التكميلي | separate plan |

Each step to production needs the owner's OK: nothing touching agents or backend ships without it.

---

## 12. Open questions (default in brackets)

- ~~Q1 — billing~~ → **on the user (D18)**.
- **Q2** — Run on every deep search, or only in conversations with threads? [every deep search]
- **Q3** — When the user answers a `user` question, should the thread move at once (score 4 → 5) without a new search? [no in v1; it moves on the next search]
- **Q4** — Free users too, now that it is billed to the user (≈ 0.3 point per search)? [yes — it rides on a deep search they already pay for]
- **Q5** — Where questions show, once a consumer exists: only through the router on the next turn, or also as chips under the reply? [router only; the assessment usually lands after the reply is shown]
- **Q6** — A search assessment still fails after its one retry: skip the merge assessment (the searches' scores stand), or run it without that search? [skip — D17 says "only when every search assessment finished OK"]
- **Q7** — Should the artifact analyzer read the assessment? [later]
- **Q8** — Should the user see the scores in «الخيوط»? [later]
- **Q9** — In a conversation with no file (no angle map), should the assessor propose threads of its own from the report? [no in v1; threads come only from the mapper]

---

## 13. Risks

- **Scores judged from the report alone.** The assessor trusts the report; a report that overclaims gives an inflated score. Phase 2 checks this; sub-queries (§6.5) later add the reranker's own verdict as a second signal.
- **Merge mode dropping a question that was not really answered.** `dropped_questions` keeps every drop with its reason and source, so phase 2 can check them.
- **Questions that ask what the file already says.** Mitigation: file summaries + memory in the input; check in the phase 2 review.
- **Over-asking.** A «بحث شامل» with many searches can keep many questions (6 searches → 24). The router will ask one or two at a time, never the list, and never repeat an open one.
- **A hung call blocks the merge assessment.** The wait-for-all has a ceiling (§4).
- **Stale threads after a re-analysis** (§8.3).
- **The angle map is weak as a fact source** (eval 11-22: fine for choosing searches, not for facts). Thread titles are labels only; scores and findings come from the reports.

---

## 14. Build log — phase 1 (2026-12-01)

Worktree `C:\Programming\LUNA_AI_search_assessor`, branch `feat/search-assessor` off master 3d861f3. UNCOMMITTED.

**New**
- `agents/memory/search_assessor/` — `models.py` (output schema §6.1; `from`/`by` renamed `asked_by`/`answered_by`: `from` is a Python keyword), `prompts.py` (`assessor-v1`, one system prompt for both modes, `[n]` stripped, report capped at 40k chars), `agent.py` (`problems` → ModelRetry ×2; `clean` by code always), `threads.py` (conversation threads = fresh maps of its attachments, «الملفات» copies via the carried map; T1… across maps), `store.py`, `runner.py` (`schedule_search_assessment`, `schedule_merge_assessment`; own ledger scope, writes serialized per conversation; finished search tasks kept so the merge can read them).
- `agents/utils/search_assessor_flags.py`; `shared/config.py` `SEARCH_ASSESSOR_ENABLED` / `_USERS`.
- Slot `search_assessor` = `_WAFER_V41_DEFAULT` (the artifact_analyzer's policy — same judging job).
- `shared/db/migrations/238_search_assessments.sql` — NOT applied.
- Tests `agents/memory/search_assessor/tests/` (re-included in .gitignore, added to the CI list).

**Hooks (flag off = nothing scheduled, no read, no call)**
- `agents/agent_search/publisher.py` — every published deep-search report (ordinary + each «بحث شامل» search) schedules `search` mode with the ENCODED report, gaps and request. `SearchPublishInput.search_request` (new, optional) carries a «بحث شامل» search's own title + focus.
- `agents/deep_search_v4/extended/publish.py` — `publish_report` passes `search_request` (encoded: the plan is stored decoded).
- `agents/deep_search_v4/extended/wiring.py` — `_assess_merged` after `_publish`: merged item published → `merge` mode (waits for every search assessment, D17).

**Build choices (Claude, not yet confirmed)**
- Thread rows are created by the assessor the first time it scores a thread, not by the mapper (the mapper is live for everyone; nothing reads rows yet).
- Merge mode's open-question list leaves out its own searches (their questions are its input).
- Rows of a replaced map are left as they are (no retire) until the carry-over phase.

**Offline test (2026-12-01, owner: "do the questions match what the user said after the search?")** — 12 past searches of 447b2760 + af38205c, read-only harness, point-in-time context, nothing written or billed.
- `assessor-v1`: 43 questions → 4 clear matches + 2 partial. Faults: re-asked what the request / memory already said (4), `fork` with no options (4), memo-only details (claim value, case numbers).
- `assessor-v2` (owner: "go and test"): new required field `why_open` per question; prompt rules "look before you ask", "a gap the user already named is a request for the document", "the law's answer, not the memo's details"; `ocr`/`fork`/`priority` must carry 2–4 options (`problems` → retry). Result: 37 questions; re-asks 4 → 1, option-less forks 4 → 0, asked for the documents instead of re-asking; matches 3 clear + ~4 partial (one run each — within noise). New fault: forced choices left out the user's real answer twice.
- Reasoning levels (owner: "use it with v4.1 flash across the 3"), same 12 searches, V4.1 Flash on Wafer, assessor-v2. On Wafer, `medium` sends the same effort as `default`, so off / high / max are the only real levels.

  | | off | high (slot default) | max |
  |---|---|---|---|
  | OK | 12/12 | 12/12 | 12/12 |
  | Validator retries | 6 (2 hit the 2-retry ceiling) | 0 | 0 |
  | Median / max seconds | 9 / 54 | 28 / 48 | 50 / 72 |
  | $ per assessment | 0.0023 | 0.0024 | 0.0037 |
  | Request scores | 3×5, 4×7 | 3×2, 4×9, 5×1 | 3×1, 4×11 |
  | Clear matches with the user's next message | 6 | 4 | 3 |

  Off also had sloppier questions: third person («هل لدى المستخدم…»), one garbled, and a re-ask of who wrote the engineering report. **Keep high.** Off's extra matches are all path/priority questions, which can be added to the prompt instead.

**assessor-v3 (2026-12-08, owner: "add a priority score to the prompt, do not change the reasoning")** — each question carries `priority` 1–3 (3 حاسم = the request's outcome / which rule or body / a running deadline · 2 مهم = one thread's score or where the next search aims · 1 تكميلي = confirms only). Prompt: order by priority, a 3 is rare; merge mode keeps the highest priority of joined questions. Code (`clean`) sorts by priority (stable) BEFORE the 5 / searches×4 cap, so the cap drops the least important. Reasoning unchanged (slot default, high). Offline rerun on the same 12 searches (12/12 ok, one retry on 447b #7): 38 questions — 7 × 3, 29 × 2, 2 × 1. Against what the user said next: the 3s were answered 3/7 (2 right after, 1 one search later); the 2s 4/29 (+3 partial); the 1s 0/2 (+1 partial). Faults: the model piles into 2 (76%); one 2 should have been 3 (447b S1 «التزام تعاقدي أم حق عيني» became the appeal's main ground in S7); a path question got 1. Output: scratchpad `v3_questions.md`.

**Next (owner OK each):** commit → apply 238 → deploy in a quiet window → `SEARCH_ASSESSOR_ENABLED=true` + `SEARCH_ASSESSOR_USERS=<test account>` → one real ordinary search + one «بحث شامل» on the test account → phase 2 review.

---

## 15. Phase 3 — follow-up questions under the reply («أسئلة المتابعة» sheet)

**Status:** PLANNED 2026-12-09, nothing built. Owner decisions from the 2026-12-08 reflect (multiple choice). Supersedes §10's "router asks the open questions": the **sheet** asks; the router only receives the answers.
**Design reference:** `.claude/plans/assets/follow_up_sheet_reference.jpg` (the owner's screenshot of the Claude app's "Asking a question" sheet).

### 15.1 Owner decisions (2026-12-08)

- **D20** — The responder **stops asking**. It writes the summary only: no `follow_up_question`, no `answer` chips. Its action chips «اقتراحات للمتابعة» stay. (Today 238 of the last 391 deep-search replies, 61%, carry its question.)
- **D21** — The assessor runs **alongside the responder**: both start the moment the aggregator's report is ready (ordinary deep search), or the moment the merger's answer is published («بحث شامل»).
- **D22** — **The reply waits for both, with a ceiling** (§15.4). Past the ceiling the reply goes out and the sheet slides up when the questions land.
- **D23** — Under the reply, a line «أسئلة متابعة نحتاج نعرفها قبل ما تكمل الإجابة». A **bottom sheet slides up on its own** over the message box, copied from the reference image, on **web and mobile**. The line reopens it.
- **D24** — Every question: the model's choices (0–3) + **«أخرى»** (free text) + **«تخطي»**. «أتحفظ عن الرد» was proposed and **dropped**. No microphone.
- **D25** — A question with no natural choices opens with the «أخرى» field ready; no made-up choices.
- **D26** — **Only حاسم (3) and مهم (2) are kept.** Code drops تكميلي (1) before storing. Order = priority; only حاسم carries a tag.
- **D27** — **Answering sends the answers as the user's message** (س/ج), and Rayhan continues — it may run the follow-up search with them.
- **D28** — A **skipped** question, or one **ignored** because the user typed something else, goes to **«الأسئلة المعلقة (n)»**: a pill just above the message box that opens the same sheet. The user answers it later.
- **D29** — **Storage: a table, one row per question per conversation** (`conversation_questions`, §15.3).
- **D30** — **Scope:** every ordinary deep-search reply + the «بحث شامل» final reply (merge mode's list; its child searches show nothing of their own).
- **D31** — **Document questions:** new kind `document`. The sheet shows «📎 إرفاق ملف» (several files, uploads while the user moves on) inside the sheet; the files ride on the same answer message (normal upload path, limits, page budget). **«من ملفاتي»** on web now, mobile later. «أخرى» + «تخطي» stay.
- **D32** — **Built by a Fable sub-agent** from the reference image, both sides.

Confirmed assumptions (owner "go", 2026-12-09):
- **D33** — Answering some questions and leaving others: the answered ones are sent, the rest go to «الأسئلة المعلقة».
- **D34** — A pending question **closes on its own** when a later search's assessment finds its answer.
- **D35** — No questions when the responder decides an earlier report already covers the question (`build_artifact = false`).

### 15.2 What the user sees

1. A deep search finishes. The reply arrives (summary only), and with it the sheet slides up: «1 من 3», the first question in large text, ✕ in the corner.
2. A choice question: numbered choices, each a title + one grey line. One tap answers and moves on. «أخرى» opens a text field; «تخطي» moves on and parks the question.
3. A `fact` question: the «أخرى» field is already open, «تخطي» beside it.
4. A `document` question: «📎 إرفاق ملف» (and «من ملفاتي» on web). Files show as chips with progress; «التالي» moves on while they upload.
5. After the last question the answers go out as one user message (س/ج + the files). Rayhan replies and continues.
6. ✕ closes the sheet; the questions stay open under the reply's line. If the user then types a new message instead, they move to «الأسئلة المعلقة (n)» above the message box.
7. Reload: no auto-open. The line under the reply and the pill stay.

### 15.3 Storage — migration 238 rewritten (still not applied)

238 is still free on master (237, 239, 239b, 240 exist): keep it, re-check before applying (memory: migration drift).

- `search_assessments` — unchanged in role: one row per assessment, `questions jsonb` kept as the assessor's **raw output** (review + merge input; child searches' questions live only here).
- `conversation_threads` — unchanged.
- **New `conversation_questions`** — only the questions actually put to the user:

| Column | Notes |
|---|---|
| `question_id uuid PK` | |
| `conversation_id`, `user_id` | FKs, cascade |
| `message_id uuid` | the assistant reply that asked it (FK `messages`) |
| `assessment_item_id uuid` | the report / merged item it came from (no FK: history) |
| `text`, `why_open` | `why_open` never shown |
| `kind` | `fact` / `ocr` / `fork` / `priority` / `document` |
| `priority smallint` | CHECK 2–3 (D26) |
| `thread text` | T-id, `request`, or null |
| `options jsonb` | `[{label, description}]`, 0–3 |
| `document text` | the paper asked for (kind `document` only) |
| `seq smallint` | order under its reply |
| `status` | `open` → `answered` / `pending` / `closed` |
| `answer jsonb` | `{choice, text, document_ids}` |
| `answer_message_id uuid` | the user message that answered it |
| `closed_by text` | `search:<item_id>` / `merge:<item_id>` (D34) |
| `created_at`, `updated_at` | |

Index `(conversation_id, status)`. RLS on, owner-only SELECT; writes by service_role only (answers go through the backend, never PostgREST).

### 15.4 Backend

**a. Assessor v4** (`agents/memory/search_assessor/`)
- Kind `document` + field `document` (the paper's name). The prompt replaces "ask for the document" phrasing and «هل لديك نسخة…؟» with this kind.
- `options: [{label, description}]` — the reference shows a title + one grey line. Max **3** (today 4). `fact` and `document` carry none (code clears them).
- Code drops priority 1 (D26) after sorting.
- New output `closed_questions: [question_id]` — open/pending questions this report or request now answers (D34). Input shows the conversation's open + pending questions **with ids**, and answered ones **with their answers** (look-before-you-ask).
- `load_open_questions` reads `conversation_questions` instead of the assessments' JSON.
- `PROMPT_VERSION = "assessor-v4"`; offline rerun on the same 12 searches before any deploy.

**b. Running alongside the responder**
- Ordinary deep search — `agents/deep_search_v4/planner/runner.py::_phase3_unified`: start the assessor task right after the aggregator (report text from `agg_output`, still encoded), run the responder, then await the assessor **up to 45 s after the responder finishes** [P]. The publish hook in `agent_search/publisher.py` stays for «بحث شامل» children only; ordinary searches are assessed here instead.
- «بحث شامل» — `extended/wiring.py`: `_assess_merged` and `_summary` start together after `_publish`; same 45 s wait after `_summary`.
- After publish: store the assessment with its `item_id`; insert the kept questions with `message_id` = the reply; apply `closed_questions`.
- `build_artifact = false` → the assessor result is dropped (D35).

**c. Delivery (SSE)**
- New event `follow_up_questions` `{message_id, questions: [{question_id, text, kind, priority, options, document}]}` after the bubble tokens, before `next_steps` / `done`. Decoded (وضع السرية) in `message_service` like `next_steps`.
- Past the ceiling: event `follow_up_questions_pending` instead; the client polls `GET …/questions` (every 3 s, up to 2 min) and opens the sheet when they land, unless the user has already sent a new message.
- Both clients must ignore unknown events: @integration-lead verifies web + shipped mobile builds before the backend flag goes on.

**d. Responder silenced** (D20)
- With the flag on for this user AND the client declaring support (below): code drops `follow_up_question` / `question_basis` and `answer` chips, and the mode prompt gets one line: do not ask the user anything; follow-up questions are shown under the reply. Flag off or old client → today's behaviour.
- Client capability [P]: `SendMessageRequest.client_features: ["follow_up_sheet"]`. An old app build keeps the responder's question, so no user loses the question while the OTA rolls out.

**e. Answers** (D27, D28, D33)
- `SendMessageRequest` gains `question_answers: [{question_id, choice?, text?, document_ids?}]` and `skipped_question_ids`. Content = the س/ج text the client builds (contract helper); document files go in `attachment_ids` as today.
- `message_service`: save the user message (Absolute Rule 7), then in the same step mark rows `answered` / `pending` — before the AI call.
- Any user message: the conversation's `open` questions not answered in it → `pending`.
- `GET /conversations/{id}/questions?status=open,pending` (sheet + pill) · `PATCH /conversations/{id}/questions` `{question_ids, status: "pending"}` (skip without sending anything). Ownership checks, Arabic errors.

**f. Router**
- History: the asking reply carries `〔[نظام] أسئلة المتابعة المعروضة: …〕` (like the chips marker), so the router knows what was asked.
- Prompt line: a message that answers follow-up questions → continue the work they were asked for (usually the follow-up deep search with the answers); never re-ask them. Its own `ask_user` is unchanged.

**g. Flags** — `FOLLOW_UP_QUESTIONS_ENABLED` + `FOLLOW_UP_QUESTIONS_USERS` (needs `SEARCH_ASSESSOR_ENABLED`). Billing on the user (D18), free users included.

### 15.5 Web (Fable sub-agent — D32)

Brief: copy `follow_up_sheet_reference.jpg`, mirrored for RTL, in Luna's tokens (Noto Naskh Arabic, light + dark, Latin digits):
- `FollowUpQuestionsSheet` — bottom sheet over the composer, slide-up from the conversation; large question text; ✕; «1 من n»; numbered choices (number box + title + grey description, dividers); bottom row «أخرى» field with pencil + «تخطي» pill; حاسم tag; `document` row («📎 إرفاق ملف» via the composer's upload path + «من ملفاتي» via the `ComposerPlusMenu` picker), file chips with progress, «التالي».
- `FollowUpQuestionsLine` under the asking reply; `PendingQuestionsPill` above the composer with the count.
- Contract `frontend/lib/contracts/follow-up-questions.ts` (shared with mobile): parse the event / API rows, build the س/ج reply. Reuse the uncommitted `ask-questions.ts` logic where it fits; `AskQuestionsDialog` itself is not used.
- Hook `use-follow-up-questions` (TanStack Query) + sheet state in `chat-store`. Auto-open on live arrival only.

### 15.6 Mobile (expo-mobile on Fable)

Same sheet, line and pill from the same contract. Upload through `mobile/src/attachments/pickers.ts`; «من ملفاتي» when the mobile library attach exists. Ships by OTA: run `fingerprint:compare` first (CRLF trap), and the backend flag waits until the OTA has reached the test device.

### 15.7 Build order (owner OK at every ship step)

| # | Step | Who |
|---|---|---|
| 0 | Rebase `feat/search-assessor` on master (8ca640b; branch is off 3d861f3) | Claude |
| 1 | Assessor v4 + offline rerun on the same 12 searches; owner reviews the questions | Claude |
| 2 | Migration 238 rewrite | @sql-migration |
| 3 | Run-alongside wiring, SSE events, responder silencing, router line, flags | Claude (+ @sse-streaming for message_service) |
| 4 | API: answers on `SendMessageRequest`, GET/PATCH questions | @fastapi-backend |
| 5 | Shared contract | Claude; checked by @integration-lead |
| 6 | Web sheet / line / pill | Fable sub-agent; graded by @frontend-dev-loop (Playwright, light + dark) |
| 7 | Mobile sheet / line / pill | expo-mobile (Fable); graded by @mobile-qa |
| 8 | Review | @security-reviewer (RLS, answer endpoint ownership) + @rls-auditor after 238 |
| 9 | Commit → apply 238 → deploy web, then backend in a quiet window (memory: redeploy kills in-flight searches) → OTA → flag on for the test account | Claude, each with owner OK |
| 10 | Live: one ordinary deep search + one «بحث شامل»: sheet, skip → pill, answer later, a document question, the router continuing; measure the added wait | Claude + owner |

### 15.8 Tests

- Assessor: `document` kind, ≤3 options, priority 1 dropped, `closed_questions` only from known ids.
- Store / message_service: answered / pending / closed transitions; any user message parks open questions; the user message is saved before the rows change.
- API: ownership, unknown ids, Arabic errors.
- Orchestration: ceiling path → `follow_up_questions_pending`; `build_artifact = false` → no questions; old client → responder still asks.
- Contract (TS): parse + س/ج reply, shared by web and mobile.
- Playwright: auto-open, choice, «أخرى», «تخطي» → pill, answer from the pill, document upload, reload = no auto-open.

### 15.9 Risks

- **Waiting adds time** — typically a few seconds (both agents ≈ 32 s), worst ≈ 45 s; measured live in step 10.
- **The sheet opening on every deep search may tire users** — the owner chose auto-open; watch skip rates in the table.
- **Pending pile-up** — questions sit in the pill until answered or closed by a later search (D34); no cap in v1 [P].
- **Router over-searching after answers** — each continued search costs the user; the router line says continue, not repeat.
- **Old app builds** — covered by `client_features`.
- **Document uploads** spend OCR pages like any upload (OCR is pages, never points).

### 15.10 Open points — Claude's defaults, not yet confirmed [P]
- The 45 s ceiling counts from the responder's end.
- The late path polls for up to 2 min.
- Options carry a one-line `description` (the reference shows it).
- ✕ leaves questions open; only a new message or «تخطي» makes them pending.
- No cap on «الأسئلة المعلقة».

### 15.11 Build log — phase 3

**Step 0 (2026-12-09):** `feat/search-assessor` fast-forwarded from 3d861f3 to master 6aa25e0, uncommitted work re-applied (one conflict, `agents/tests/test_wafer_provider.py`: master's slot list + `search_assessor`). 83 tests pass.

**Step 1 (2026-12-09) — assessor-v4:** kind `document` + field `document`; `options: [{label, description}]`, max 3, none on fact/document; code drops priority 1 (D26); `closed_questions` (Q-labels of open/pending questions now answered → `closed`, `closed_by = search|merge:<item_id>`); earlier questions reach the model with labels, status and answers. Store: `load_conversation_questions`, `insert_questions`, `close_questions`, `answer_text` (table `conversation_questions`, migration still to write in step 2). Runner writes question rows only when `shown` — `SearchPublishInput.in_extended` (new, set by «بحث شامل» publish) → `shown = False`; merge rows are shown. `AssessorResult.question_rows` for the step-3 SSE event. Tests: 61 assessor + 323 publisher/extended pass.

Offline rerun, same 12 searches, reasoning high (owner: unchanged): 12/12 ok, 1 retry (af38 S5).

| | v3 | v4 |
|---|---|---|
| Questions shown | 38 (incl. 2 تكميلي) | 38 (1 تكميلي dropped by code) |
| حاسم / مهم | 7 / 29 | 9 / 29 |
| Kinds | fact 24 · fork 10 · priority 3 · ocr 1 | fact 15 · **document 12** · fork 8 · priority 3 |
| Choices > 3 | 6 | 0 |
| حاسم answered by the user's next message(s) | 3/7 | **5/9** (4 right after, 1 one search later) |
| Earlier questions closed | — | 10, all plausible; 3 clearly right (body that ruled, notification date, what the user challenges) |
| Median s / max s | 32 / 75 | 61 / 110 |
| Output tokens median | 4,156 | 4,488 (+8%) |
| Wafer speed (median tok/s) | 134 | **91** |
| $ each (ledger 0.10/0.28) | 0.0025 | 0.0029 |

Notes: the v3 miss is fixed — «فسخ فقط أم استرداد العقار» is now حاسم and the user answered it next. Faults: document requests pile up (af38 S3 asks for 3 papers + 2 facts; the user said they were already attached elsewhere); memo details remain (claim value ×2, filing date). **The slowdown is Wafer's speed today, not the prompt** — but it matters now: with the reply waiting (D22), a 61 s median assessor vs a 32 s responder means ~30 s of waiting, and the slow tail passes the 45 s ceiling.

**Owner 2026-12-09: "go and build all steps"** (background agents allowed). Branch re-synced to master 150b682 (241/242 landed; 238 still free).

**Step 1b — assessor-v4.1:** at most 2 `document` questions per report (code cap `MAX_DOCUMENT_QUESTIONS` + prompt line), from the v4 offline fault. `answer_text` reads the contract's `{choice, text, document_ids}` (the migration agent caught a `label`/`choice` mismatch).

**Step 2 — migration 238 rewritten** (sql-migration agent; NOT applied): `conversation_questions` per §15.3 + user_id / answer_message_id indexes, CHECKs (options array ≤3 via CASE, seq ≥1, answer object), `update_updated_at()` trigger, RLS owner-SELECT, REVOKE anon/authenticated, GRANT service_role, pre/post assertion blocks. Live read-only check (Claude, 2026-12-09): none of the three tables exists, `update_updated_at()` exists, messages/conversations/users PKs are uuid.

**Step 3 — wiring (Claude):**
- `agents/utils/follow_up_flags.py` — `FOLLOW_UP_QUESTIONS_ENABLED/_USERS` (+ assessor on), ContextVar for `client_features: ["follow_up_sheet"]`, `follow_up_sheet_active`.
- Runner: `BesideAssessment` / `start_beside_assessment` — model + context start when the report is ready; rows wait for `bind(item_id)` or `drop()` (D35); `questions()` waits until `reply_ready_at + FOLLOW_UP_CEILING_S` (45 s) → rows / `None` (late) / `[]`; never cancels. `wait_for_questions(task)` for merge mode. Every stored batch is named on the reply (`note_questions_on_message` → `messages.metadata.follow_up_questions`, `_pending=false`) so the late path reaches history too.
- Planner: `PlannerDeps.on_report_ready` hook (set by the orchestrator) runs right after retrieval, before the responder, on both responder paths; `PlannerTurnResult.assessment`. With the sheet active (flag + client): `ResponderInput.questions_below` adds `QUESTIONS_BELOW_NOTE` to the turn message and code drops `follow_up_question` / `question_basis` / `answer` chips. Off → the call is byte-identical (`sheet` kwarg only when true).
- Orchestrator `_run_deep_search`: hook built from `assessment_inputs()` (shared with the publisher: same encoded request/report/title/gaps); `assessed_beside` stops the publish hook from a second run; after publish → bind/drop + wait → `SpecialistResult.follow_up_events` (`follow_up_questions` with public rows — no why_open/thread — or `follow_up_questions_pending`), yielded after `follow_up` and before `next_steps` at all three deep-search delivery sites.
- Publisher hook: always `shown=False` now (shadow only; shown questions come from the beside run or the merge).
- «بحث شامل»: `_assess_merged(shown=flag)` returns the merge task; the summary responder gets `sheet`; after `_summary` the final reply waits (`wait_for_questions`) → events.
- Router: new bullet for `〔[نظام] أسئلة المتابعة المعروضة تحت هذا الرد: …〕` — the «س/ج» answer message routes like an answer to the responder's question (deep_search → `CheckPriorReports` with the tag's WI-N); never re-ask. History note builder (`build_follow_up_questions_note`, order: question → questions → chips); planner + responder context notes name the tag.
- Tests: assessor 68, wiring 13 (`agents/tests/test_follow_up_questions_wiring.py`), deep_search/responder/router/utils suites 1319 + 1321 pass (2 pre-existing collection errors from relative imports, untouched).

**Step 5 — contract (Claude):** `frontend/lib/contracts/follow-up-questions.ts` + SSE map (28 names) + `SendMessagePayload.client_features/question_answers/skipped_question_ids` + `MessageMetadata.follow_up_questions(_pending)`; 8 node tests pass.

**Steps 4, 6, 7** — backend API (fastapi-backend), web (nextjs-frontend on Fable), mobile (expo-mobile on Fable): running in parallel.

**Step 4 — backend API (fastapi-backend):** `question_service.py` + GET/PATCH `/api/v1/conversations/{id}/questions` (allow-listed columns; strict ownership on PATCH, read-access on GET → a shared demo gets `[]`); `SendMessageRequest.client_features/question_answers/skipped_question_ids`; message_service records answers after the user message is saved and before the AI call (answered → `answer {choice,text,document_ids}` + `answer_message_id`, every other open → pending), sets the client-sheet ContextVar right before the pipeline task is created, relays both events (decode tail flushed first) and persists `follow_up_questions(_pending)` at `done`. `backend/tests/test_follow_up_questions.py` (54).

**Step 6 — web (Fable):** `FollowUpQuestionsSheet` / `FollowUpQuestionsLine` / `PendingQuestionsPill` / `FollowUpDock`, `use-follow-up-questions` (live open, late poll, reload refetch, park) + `use-follow-up-uploads`; every send carries `client_features`; 42 preview screenshots (desktop/mobile × light/dark). tsc + lint pass; `npm run build` needs a reachable backend for static generation (worktree has no env) — compile/lint/type stages pass.

**Step 7 — mobile (Fable):** sheet inline in the keyboard bar (composer hidden, not unmounted), line in `AssistantBody`, pill above the composer, `useFollowUps` + controller/store; JS only (no package/app.json/eas.json change → OTA-safe). 735 tests, tsc, lint, Android export pass. NOT checked on a device.

**Step 8 — reviews (integration-lead + security-reviewer, read-only):** no critical/high, no blocking contract mismatch. Fixed the same day:
- **Gate on the client (integration #1):** the beside assessment, the 45 s wait and the merge's shown questions need `follow_up_sheet_active` (flag AND client declared `follow_up_sheet`). Store builds and the headless editorial bot keep today's reply: no wait, no unseen questions, no misleading history tag.
- **Metadata race (security medium, integration #2):** one writer per reply. Normal path → message_service from the event at `done`; late path → `_finish_late` (runner) waits for the task AND for message_service's last save (`follow_up_questions_pending: true` visible, up to 180 s), then names the questions and clears the flag (also with no rows, so clients stop polling). `_store` never writes the reply.
- **Late rows after the next message (integration #7):** `_finish_late` parks them `pending` when a newer user message exists.
- **Lengths (security low, integration #3):** `clean()` caps label 120 / description 300 / question 500 / document 200 (word-boundary clip); web + mobile clip `choice` to 300.
- **Prompt surface (security low):** open questions and typed answers are flattened to one line, ≤500 chars, before the assessor prompt.
- **document_ids (security low):** an answer keeps only ids this send actually linked (`_insert_attachment_links` returns the owned ids).
- **Defence in depth:** `close_questions` / reply reads+writes filter on `conversation_id`.
- **GET newest 100 (integration #6)**, live rows carry `created_at` (#5), web reload poll counts from mount not `created_at` (#4), web ✕ parks skipped like mobile and mobile live-open shows only open rows (#8), mobile poll stops on 401/403/404/422 (+426), README count 28.
- Not done (pre-existing / drift risk only): no app-wide Arabic `RequestValidationError` handler (FastAPI's English 422s app-wide); request limits hand-copied in web + mobile instead of `@contracts`.

Tests after the fixes: assessor + wiring + backend questions + extended + angle_mapper 1363 pass; earlier combined agents/backend run 1520; contracts 169; mobile 735; web tsc + lint.

**Step 9 — NOT started (each needs owner OK):** commit → apply 238 (BEFORE the backend deploy: GET is not flag-gated and would 500 without the table) → deploy web, then backend, in a quiet window (kills in-flight searches) → OTA after `fingerprint:compare` → `FOLLOW_UP_QUESTIONS_USERS` = test account. Then @rls-auditor live, @mobile-qa on the emulator, step 10 live test.
