# «البحث التكميلي» — completion mode of deep search

**Status:** DEPLOYED 2026-12-13 19:27 AST — master `deecd83` (backend + frontend SUCCESS), flags set on luna-backend for the 2 test accounts (enterprise@ `32c10d30…`, xl0rch `c5f4cff0…`). Built on worktree `C:\Programming\LUNA_AI_supplementary`, branch `feat/supplementary-search` off master `0a3f611`.
- Interfaces between the build agents: `supplementary_build_contract.md`. Reports: `agents_reports/followup_search/build_A.md`…`build_E.md`.
- Lead re-check: 952 Python tests pass (the only error is `test_long_message_review`, which also fails on master); `tsc` is clean. With the flag off, a mocked ordinary turn has the same sha256 as master.
- **Next:** live tries in the test accounts (owner), then the replay (§11). Rollback = unset `SUPPLEMENTARY_SEARCH_ENABLED` (restarts the backend).
- New test files are git-ignored like the existing ones: commit them with `git add -f`.

**Origin:** the design came out of /reflect, 2026-12-12 and 12-13, and the owner approved it with "go with your option, your conclusions are correct".
**Code name:** `supplementary`. Do not use the name `completion_search`: that is already the exact-text helper («النصوص المثبّتة», `agents/completion_search/`, plan `completion_search.md`).
**Rollout (D19):** test accounts first, behind `SUPPLEMENTARY_SEARCH_ENABLED` + `SUPPLEMENTARY_SEARCH_USERS`. The accounts are enterprise@ and xl0rch, the same two that have the search assessor today. **EVERYONE since 2026-12-13 ~20:03 UTC (owner "ship for all users")**: `SUPPLEMENTARY_SEARCH_USERS` set to `""` on luna-backend, code at 11840aa. Rollback: put enterprise@'s user_id back in `SUPPLEMENTARY_SEARCH_USERS`, or set `SUPPLEMENTARY_SEARCH_ENABLED=false`.
**No new LLM agent.** The planner, the expanders and the aggregator already exist. Grading the earlier sub-queries and carrying their sources over is done in code.
**No database change (owner question 12-13):** no new table, no new column, no new index (§10).
**Revised 12-13 (owner):**
- the planner picks **at most 2** reports;
- the aggregator reads **no summaries**, only the picked reports in full;
- the aggregator may **name an earlier card** («كما ظهر لنا في WI-1»), and the web renders that alias as a dark-green link (D20, §8.3).
**Base:** master `0a3f611`. The only agent changes since the clean checkout are search-first's small edits to `planner/deps.py`, `planner/prompts.py`, `planner/runner.py` and `agents/orchestrator.py`. Re-check line numbers at build time.
**Rule:** nothing in `agents/` or `backend/` changes without the owner's OK at each step (`feedback_no_unapproved_agent_backend_changes`).

---

## 1. What it is

A deep search has run (WI-1), then the user brings something new:
- an attachment;
- facts, including answers from the «أسئلة المتابعة» sheet;
- or a thread that wasn't discussed.

Today the turn goes like this:
- The router sends it to `CheckPriorReports`.
- The artifact analyzer answers from the report or offers a search.
- Any search that follows is a **full new deep search**. Its only memory of WI-1 is the `prior_coverage` block, which says "take it as given, do not search for it again and do not repeat it".

What goes wrong as a result, measured on 5 real conversations (`agents_reports/followup_search/candidates_2026-12-12.md`):
- About half of the sub-queries repeat an earlier one, judged by legal point.
- 27% of the sources cited in later reports had already been cited earlier in the same conversation (30 days).
- Conclusions flip silently: in convo `0db9eb47`, WI-6 and WI-7, 12 minutes apart, disagree on whether the agency may hold back the worker.

«البحث التكميلي» is the same pipeline (planner → reg + case expanders → aggregator) told what came before:
- **The planner** names the earlier reports the new information bears on, and the open points it touches.
- **The expanders** see the earlier sub-queries, each graded. They retry the ones that failed, skip the ones that settled their point, and don't re-search the ones whose sources are handed over.
- **Sources** that an earlier search kept but its report never cited are copied straight into the new search's references, without searching again.
- **The aggregator** reads the earlier report and writes only what is new. It reminds the reader of settled points by naming the card, and says openly when a conclusion changes.
- **The output** is a new card (WI-2) that records which report it completed.

---

## 2. Owner decisions

| # | Decision | When |
|---|---|---|
| D1 | **The planner** decides completion vs ordinary search, by naming the earlier reports the new message builds on. | 12-12 |
| D2 | **The artifact analyzer stays in front.** Completion replaces the search it starts, either when it finds the report insufficient, or when the user says «نعم ابحث» after a partial answer. | 12-12 |
| D3 | The output is a **new card**, not a new version of WI-1. | 12-12 |
| D4 | The aggregator reads the earlier report's **full text, without its reference list**. A reminder names the card («في WI-1 …») and carries no `[n]`. The `prior_coverage` line "do not repeat it" is replaced by the reminder rule. | 12-12 |
| D5 | The planner picks **at most 2** earlier reports. The expanders get their sub-queries, plus the sub-queries of their chain (D13). | 12-12, cap lowered from 3 to 2 on 12-13 |
| D6 | The search **starts from the assessor's points** (`missing`, `closes_with`, `search_hint`). | 12-12 |
| D7 | **The planner reads the threads** too. They are not only for the router. | 12-12 |
| D8 | **Grading earlier sub-queries.** "Cited" means distinct kept sources that appear in the report's references. **G1, retry in new wording:** kept nothing, or kept 1–2 with ≤1 cited. **G2, settled, don't repeat:** 2+ cited. **G3, copy the kept results instead of searching:** ≤1 cited and 3+ kept. | 12-12 |
| D9 | G2 means **assume the earlier report answered it**. The expanders may still write **new** sub-queries on a G2 point when the new facts change it. | 12-12 |
| D10 | G3 copies **only the uncited kept sources**, with a **ceiling of 20** per completion search. Order: high relevance first, then the number of sub-queries that kept the source, then the most recent report. | 12-12 / 12-13 |
| D11 | **No assessor gate.** The planner sees the summaries of the **last 5** searches (today it sees 10) and picks from them. | 12-13 |
| D12 | Start from the assessor points **the new information touches**, especially when it is an attachment. | 12-13 |
| D13 | **Chain.** WI-2 records which report it completed. When WI-3 completes WI-2, the expanders grade the sub-queries of both WI-1 and WI-2, and the carried sources may come from either. The aggregator reads **only the reports the planner picked, in full, and no summaries**. WI-1 reaches it only if the planner picks it as one of the 2. The chain is followed only within the last 5 searches. | 12-13, revised the same day: no summaries |
| D14 | The planner **never takes up a thread on its own**: only points the new information touches. | 12-13 |
| D15 | **«بحث شامل» as the earlier report:** the aggregator reads the merged answer; the grading runs on its child searches' sub-queries; copies come from the children's artifacts; the completion itself runs as **one ordinary search**. | 12-13 |
| D16 | A changed conclusion is **always stated openly**. | 12-13 |
| D17 | The planner passes down **what the new information rules out** (for example «لا إقرار»). | 12-13 |
| D18 | Grading uses the reranker's kept counts, **never** `sufficient`, which has been TRUE on every sub-query since 11-20. | 12-12 |
| D19 | **Test accounts first.** | 12-13 |
| D20 | The aggregator may **point to an earlier report by its alias**, for example «كما ظهر لنا في WI-1». The web renders the alias as a **link in dark green, the same style as links in chat**, and it opens that card. | 12-13 |
| D21 | **No new tables or columns.** | 12-13 |
| D22 | **A source is carried at most once.** If a completion carried a source into a report (`metadata.supplement.injected`, any live report of the conversation) and that report did not cite it, it went unused twice and counts as **sufficient**. Either way it is never carried again. A G3 sub-query whose uncited sources were all carried once already becomes **G2 (`exhausted`)**, «حُسم في» the report they went to. Metadata `supplement.exhausted` counts these. Owner, after convo 94c9af18, where 5 patent sources were carried twice and cited 0 times. | 12-13 |
| D23 | **How a carried source is cited and how `WI-n` looks.** When the new report cites a carried source, the web shows the «WI-n» chip of the search it came from in place of «[n]». The chip still opens the source, as «[n]» does; the reference card keeps its number. The mapping comes from `supplement.carried` ∩ `supplement.injected`, and the aggregator is unchanged. Every «WI-n» in a report (the D20 reminder links too) now uses the `WiBadge` chip look, not the green underlined link. Owner's screenshot; choice: «WI chip opens source». | 12-13 |
| D24 | **The planner recalls an earlier report's sources by id; it never fetches them again.** Under each report in `<prior_searches>`, the planner sees `<cited_refs>`: the sources that report cited (`workspace_item_references.used`), one line each with an id and a **title only** («WI-2·2 — لائحة التسجيل الاختياري…: المادة الأولى»). The title is the law name plus the chunk heading (`chunks_v2.title`, or the chunk's first line when that title is an ingest id); for other source types it is the card title. At most 30 lines per report. The new decision field `recall_refs` (at most 10, only with `supplements`) is settled in code against the ids shown, one per source. Each recalled source is rebuilt from its report's stored search results, as a carried source is: it goes **first, inside the same 20-source ceiling**, it is citable (as the new report's own «[n]», D25), and it is listed in `supplement.carried` with `recalled: true` plus `supplement.recalled`. The expanders get the titles only (`<recalled_sources>`, split by side). The fetch tool's «a prior search cites it» case now reads «recall it, never fetch it» for a flagged decider. The trigger was turn 4 of 94c9af18: 3 fetches (one a repeat of WI-2 [2]), 3 planner requests, 67k tokens. A replay with this change ran 3× on that turn: 0 fetches, 1 request, 17.4k tokens, 4–5 recalls each time, WI-2·2 every time. Owner. | 12-13 |
| D25 | **A recalled source is the new report's own reference.** The user asked about it, so in the new report it cites as «[n]» and sits in that report's reference list like a fresh result. It does not get the «WI-n» chip D23 gives a carried source. The frontend skips `supplement.carried` entries with `recalled: true` when it maps chips. The backend is unchanged: the source was already an ordinary reference of the new report. Once cited it is a `used` reference of WI-(n+1), and the stored search results hold its row (it is injected before the URA is kept), so a later completion's planner sees it under WI-(n+1)'s `<cited_refs>`. Owner. | 12-13 |
| D26 | **Recalled sources are framed neutrally: never «what the user asked about».** That framing would bias both agents and is often untrue. **Aggregator:** each report in `<prior_reports>` carries `sources="7, 9"` on its tag. These are this turn's `[n]` for the recalled sources that report cited, computed from its own citations (`cited_by_report`) and mapped to numbers at render time. One rule line says: those are the texts behind the report's conclusions; when the answer relies on one, cite its `[n]`. `COMPLETION_PROMPT_VERSION` = `completion-v2`. The owner rejected a per-source planner remark: it is the planner's own reading, and it adds planner output on every turn. **Expanders:** each recalled source goes **in full**, as the same text the aggregator reads (`render_aggregator_content`), cut at 6,000 characters (corpus average 2.9k, p90 5.2k). It goes as `<source from title>` inside `<recalled_sources>`, on its own side, with the note «texts this search already has, important for understanding the question … write no sub-query to find them again». The owner chose full text over the chunk summary. On turn 4 of 94c9af18 with run 1's 4 picks: 13.5k characters to the reg expander, and WI-2's tag lists all 4. Owner. | 12-13 |

Details Claude adds in this plan that were not discussed one by one are marked **[P]**. They follow from the decisions above. Change any of them before the build starts.

---

## 3. One turn, end to end (flag on)

1. **Router: unchanged.** A follow-up still goes to `CheckPriorReports` when it fits. A new attachment or a new question may go straight to deep search, as today.
2. **Analyzer: unchanged (D2).** Sufficient → it answers. Partial or insufficient → the search it starts is dispatched with `analyzer_handoff`, as today.
3. **Planner (§4).** It sees:
   - `<prior_searches>`: the last 5;
   - `<open_points>`: the threads plus each report's own unresolved point;
   - the latest message and attachments.

   If the new information bears on earlier reports, it fills:
   - `supplements`: WI aliases, at most 2;
   - `completion_points`: the ids of the points the information touches;
   - `planner_brief`, with a «ما غيّرته المعلومة الجديدة» part (D17).

   Otherwise `supplements` stays empty and the turn is an ordinary search, byte for byte as today.
4. **Bundle (code, §5).** It resolves the chain (D13) and loads, for every report in it:
   - `content_md`, for the picked reports only;
   - `retrieval_artifacts.ura_json`;
   - `reranker_runs` and `workspace_item_references`.

   It then grades every earlier sub-query G1/G2/G3 and picks the sources to carry over, up to 20.
5. **Expanders (§7).** A new `<completion>` section in their user message holds the chosen points and the graded earlier sub-queries.
6. **Retrieval runs as usual.** After `enrich_ura`, the carried sources are appended to the URA (§6), where they are ordinary citable references.
7. **Aggregator (§8)** receives:
   - `<prior_reports>`: only the reports the planner picked (at most 2), in full, references stripped, with no summaries;
   - `<completion_focus>`;
   - the completion rules, added to whichever of its prompts is selected.
8. **Publish.** It is a new card. `metadata.supplements` holds the item_ids it completed; `metadata.supplement` holds the chain, the grade counts, the carried ref_ids and the points.
9. **Assessor: unchanged.** It assesses WI-2 like any report.

If any step in 4–7 fails, the turn **falls back to an ordinary search**, with a log line. It never blocks the turn. **[P]**

---

## 4. Planner

### 4.1 What it sees (flag on)

- **`<prior_searches>` limited to the last 5 (D11).** `_PRIOR_SEARCH_LIMIT` (`agents/orchestrator.py:804`) becomes 5 for flagged users only. The «بحث شامل» family logic next to it (~line 978, "its oldest reports may…") uses the same limit; keep its rule, which reaches past the limit when a merged item is present.
- **Chain marker.** A report that completed others renders with `supplements="WI-1"` on its tag, so the planner sees the chain.
- **`<open_points>`** (new; rendered only when there is something to show) **[P]**:
  - **One `R{wi_seq}` line per report shown that has an assessment** (`search_assessments.item_id`): the request-level score, `finding`, `missing`, `closes_with`, `search_hint`. A report without an assessment gets no line (D11, no gate).
  - **One `T{n}` line per thread of the conversation's angle maps**, from `attachment_angles` plus `conversation_threads` (`load_thread_rows`): title, side, score (no row = 1, «لم يُبحث»), lean, finding, missing, closes_with, search_hint.
  - **Pre-marked threads.** When the latest message answers a «أسئلة المتابعة» question, the thread that question belongs to is marked `answered_now="true"` **[P]**.
  - Today only the two test accounts have assessments, so this block is empty for everyone else. That matches D11.

### 4.2 New decision fields (`planner/models.py::PlannerDecision`)

| Field | Type | Rule |
|---|---|---|
| `supplements` | `list[str]`, default `[]` | WI aliases from `<prior_searches>` whose ground the new information builds on, most relevant first. At most 2. Empty means an ordinary search. |
| `completion_points` | `list[str]`, default `[]` | `T{n}` / `R{wi}` ids from `<open_points>` that the new information touches (D12, D14). Only allowed when `supplements` is set. |

**Validator (code, not the model):**
- Unknown aliases or ids are dropped.
- Both lists are capped (2 and 8 **[P]**).
- `completion_points` is cleared when `supplements` is empty.
- `supplements` is cleared when the turn plans a «بحث شامل», because a completion is always one search (D15).
- With the flag off, both are cleared. So with the flag off, the turn is unchanged even if the model fills them.

**Schema check at build time:** if the planner agent is built per call, pick a subclass output type only for flagged users, so the flag-off schema stays byte-identical. If it is built once, accept the two empty optional fields in everyone's schema. Write down which one was done.

### 4.3 Prompt section (flag on only; appended like `ALREADY_COVERED_RULE`)

The decider prompt gets a section «البحث التكميلي». It says:
- When the latest message brings new information (an attachment, facts, an answer to a sheet question, a thread not yet discussed) that bears on an earlier report in `<prior_searches>`, name that report in `supplements`. Name at most 2, most relevant first.
- Pick in `completion_points` only the points the new information touches. A point it does not touch stays out, even if it is open (D14). An attachment touches the threads its content speaks to (D12).
- In `planner_brief`, under «ما غيّرته المعلومة الجديدة», write what the new information establishes and what it **rules out** (D17).
- A new question with no bearing on an earlier report gets an ordinary search: `supplements` stays empty.
- When nothing is new and an earlier report already answers the message, set `already_covered`, as today. Completion is for new information, not for re-asking.

The section must not restate the user's request (`feedback_no_query_restatement`). Points are chosen **by id**, and the orchestrator renders the stored text downstream verbatim. The planner never retypes them.

---

## 5. Grading the earlier sub-queries (code, D8, D9, D18)

### 5.1 Which reports

The **graded set** is:
- the picked reports;
- their chain ancestors (`metadata.supplements`, followed recursively, only among the last 5 searches, with a guard against cycles);
- for a «بحث شامل», its child reports through the merge family links (`shared/workspace/merge_family`, D15).

### 5.2 Data (all already stored; no migration)

| Need | Source |
|---|---|
| Sub-queries: index, text, domain | `retrieval_artifacts.ura_json.sub_queries[]` (`index`, `query`, `rationale`, `domain`, `kept_count`) |
| What each sub-query kept | `reranker_runs` (`ura_id` → `retrieval_artifacts.ura_id`; `sub_query_index` uses the URA's global numbering), `kept_results[].ref_id` = bare uuid |
| Which kept source the report cited | `workspace_item_references` (`wi_id`, `n`, `item_id`, `ref_id`) joined to the `[n]` marks in `content_md`, read with regex `\[([0-9][0-9,، ]*)\]`. Cross-check against `used`; if `used` turns out to be exact, use it. |
| Full text of a carried source | the same artifact's `ura_json.high_results` / `medium_results` (keyed `ref_id` = `reg:<uuid>` etc.) |

**Cited, chain-wide [P]:** a kept source counts as cited if **any report in the chain** cites it. So once WI-2 cites a source carried from WI-1, WI-1's sub-query moves up a group in the next round.

### 5.3 Groups

| Group | Rule | What the expanders are told |
|---|---|---|
| **G1** | kept 0, or kept 1–2 with ≤1 cited | «لم يُجب»: retry only if it bears on the request, **in new wording or with the new facts**, never verbatim |
| **G2** | 2+ cited | «حُسم في WI-n»: don't repeat it. A **new** sub-query on this point is allowed only when the new facts change it (D9). |
| **G3** | ≤1 cited and 3+ kept | «نُقلت مصادره»: its uncited kept sources are already in the references (§6), so don't search it again |

**Guards:**
- `domain = 'articles'` (texts the planner fetched; never reranked) is not graded.
- A sub-query over 1,000 characters is skipped. 12 corrupted ones in prod reach 130,391 characters (447b2760 WI-8). **[P]**
- `sufficient` is never read (D18).

**Display cap [P]:** at most 60 earlier sub-query lines go to each expander. G1 comes first, then G2, then G3. Within each group, the picked reports come before their chain ancestors, and the most recent first. One «بحث شامل» can bring 100+ sub-queries.

---

## 6. Carried sources (G3, D10)

- **Candidates:** the kept sources of G3 sub-queries that no chain report cites.
- **Dedupe:** by `ref_id`, across the graded set and against what the new search finds. If the fresh retrieval finds the same source, the fresh copy wins.
- **Order:** relevance `high` before `medium`, then the number of earlier sub-queries that kept it, then the most recent report.
- **Ceiling: 20.** The source text is rebuilt from the earlier `ura_json` rows into the typed URA result classes (`ura/schema.py`: `RegURAResult`, `CaseURAResult`, `PrincipleURAResult`, …), so nothing is fetched again.
- **Injection (`supplementary/carry.py::inject_carried`):**
  - It runs after `enrich_ura` and after `pin_article_40`, the same pattern as `ura/pinned.py`.
  - Each source is appended at the **end** of its tier (`high_results` or `medium_results`), so fresh sources keep the low `[n]` **[P]**.
  - `appears_in_sub_queries=[]`: their indexes belong to another URA. Article 40 already shows that an empty list renders.
  - **No new schema field** (build decision 12-13): a `carried_from` field on `URAResultBase` would add `"carried_from": null` to every stored `ura_json`. Origins live in `CompletionBundle.carried` and in WI metadata (`supplement.carried`).
- Carried sources become ordinary rows in WI-2's `workspace_item_references`, through the normal publish path.

Size, measured over 14 days:
- one URA row is about 4–4.5k characters of JSON at the median for regulations and cases (p90 7–9k);
- principles are about 0.8k;
- the aggregator's rendered view is smaller.

So the 20-source ceiling bounds the extra input. Measure it in §11.

---

## 7. Expanders (reg + case)

- **What they receive.** `build_expander_user_message` in `reg_compliance_search/prompts.py:316` and `case_search/prompts.py:717` gets a new optional argument `completion: CompletionBrief | None`. It is threaded the same way `context_blocks` is: reg through `_run_reg_compliance_phase` → `reg_compliance_graph` state, case through `run_case_search` → `LoopState`. When set, a `<completion>` section is rendered **outside** `<context_blocks>`: the existing rule says context blocks are background and never drive the search, and this section is a directive. It holds:
  - **`<focus>`**: the chosen points' stored text (`R`/`T` lines: missing, search_hint), verbatim. This is where the search starts (D6, D12).
  - **`<earlier_sub_queries>`**: one line per graded sub-query: group, report alias, domain, text.
- **Every round.** The section is rendered in round 2+ as well, so weak-axis retries don't repeat settled queries.
- **Prompt rule.** It lives inside the `<completion>` section of the user message (build decision 12-13). The rule is a constant in each expander's `prompts.py`, and the builder wraps it around the data. The expander **system** prompts stay unchanged. The rule says:
  - start from `<focus>`;
  - G1 may be retried, only re-worded or with the new facts;
  - G2 is not repeated, though a new angle is allowed when the new facts change the point;
  - G3 is never searched again;
  - anything new the request needs gets its own sub-queries, as usual.
- **Sector picker and rerankers: unchanged.** The section is built per recipient, like case documents (`_case_documents_for`), so it never reaches `_select_forwarded_blocks`.

---

## 8. Aggregator

### 8.1 Input (`aggregator/models.py::AggregatorInput`)

The new field is `prior_reports: list[PriorReport]` (default `[]`, so a flag-off turn is byte-identical).
- **Full text, at most 2 reports.** Only the reports the planner picked, in full, as `{alias, title, body_md}` (D4, D5, D13). `body_md` is `content_md` with the `[n]` marks and the file chips `[F3·S7]` removed, and with the reference section removed if one is embedded.
- **No summaries.** Older chain links that weren't picked don't reach the aggregator at all; their sub-queries still reach the expanders.
- **«بحث شامل».** The merged answer is the body (D15).

Size: report `content_md` is a median 7.7k characters and p90 12.1k (30 days, 1,174 reports). Two reports at p90 come to about 24k characters.

`build_aggregator_user_message` renders:
- `<prior_reports>` before `<context_blocks>`;
- `<completion_focus>`: the same chosen points as the expanders, verbatim.

### 8.2 Rules (`with_completion(prompt)`, same pattern as `with_file_refs`)

These rules are added after the context-blocks rule (`aggregator/prompts.py:101`) in **every** prompt key. They are versioned `COMPLETION_PROMPT_VERSION`, and they compose with the file-refs rules. Written in Arabic in code; their content:

1. **What came before.** `<prior_reports>` is what earlier searches settled. Don't answer it again.
2. **What to answer.** Answer the new information and the points in `<completion_focus>`. That is the answer.
3. **Reminders and pointers.** When a settled point matters to the new answer, recall it in one sentence that names the card: «في WI-1 تقرّر أن … لكن ذلك لا يصح إلا إذا …», or point the reader there: «كما ظهر لنا في WI-1» (D20).
   - Write the alias bare, as `WI-<n>`, with no brackets, so it can't be mistaken for an `[n]` citation or a file chip.
   - Name only the aliases of `<prior_reports>`.
   - A reminder carries **no `[n]`**. `[n]` comes only from `<references>`, as everywhere (D4).
4. **Changed conclusions.** When the new facts or sources change a conclusion of an earlier report, say so openly: what was concluded, what changed, why (D16). Never flip silently.
5. **What is ruled out.** When it matters, say what the new information rules out (from `planner_brief`, D17).
6. **Carried sources** are ordinary references; cite them with `[n]`.

**Length:** the `detail_level` budget is unchanged. A completion is a delta, so it should come out shorter. Measure in §11.

**Open (E):** the owner's own aggregator list stopped at "2. t…". If it meant a rule beyond 1–6 above, add it here.

**Alias check (code) [P]:** after the aggregator runs, any `WI-<n>` in its text that is not one of the `<prior_reports>` aliases is logged. It is left as plain text, and the web won't link it unless the card exists (§8.3).

### 8.3 Web: «WI-1» as a link (D20)

- **Where.** A report body is rendered by the chat's `MarkdownRenderer` (`frontend/components/chat/MarkdownRenderer.tsx`), through `ArtifactPreview` / `AgentSearchViewer`.
- **What changes.**
  - `MarkdownRenderer` gets an optional `wiLinks` prop: the `wi_seq → item_id` map plus an open handler.
  - With the prop set, the text pattern `WI-<n>` becomes an in-app link. The renderer also accepts `WI_<n>` **[P]**. Code blocks and existing links are left alone.
  - Without the prop, rendering is unchanged.
- **Look.** It uses the class chat links already use, `text-primary underline underline-offset-2 hover:text-primary/80`: the brand's dark green.
- **Click.** It opens that card in the workspace pane (`openWorkspaceItem`), never in a new tab.
- **Map.** The viewer builds the map the way `NoteEditor` already does (`useConversationWorkspace` → `wi_seq → item_id`, `NoteEditor.tsx:208`).
- **Degrade.** An alias with no card in this conversation stays plain text: the card may have been deleted, or the alias may be wrong. Same rule as `canOpenSourceWi` in `NoteEditor`.
- **Ships to everyone.** It only links aliases that exist, so it is harmless where the aggregator never writes one. Ship it **before** step 5, so the test accounts see links from their first completion.
- **Not in this plan:**
  - Mobile shows `WI-1` as plain text until its renderer gets the same change.
  - PDF/Word export keeps it as plain text.
  - The writer's own rule is unaffected: drafts use «مرفق رقم n», never WI-N.

---

## 9. The analyzer's handoff (`agents/utils/prior_coverage.py`)

- **Header swap.** When the turn is a completion, `render_prior_coverage(handoff, completion=True)` keeps "do not search for it again" for the expanders. It replaces "do not repeat it" with the reminder rule (D4).
- **Flag off or not a completion:** the header is byte-identical.
- **One picture.** On a completion, the analyzer's `restatement`, `covered_quotes` and `missing` go down alongside `<prior_reports>`. They don't compete: `prior_coverage` says what the analyzer found, and the report is what it found it in.

---

## 10. Storage, masking, flags

- **No new table, no new column, no new index (D21).** Checked on prod on 12-13:
  - **What the grading reads:** `reranker_runs`, `retrieval_artifacts`, `workspace_item_references`, `workspace_items`. Each already has the index the lookups need: `reranker_runs.ura_id`, `retrieval_artifacts.artifact_id`, `workspace_item_references (wi_id, n)` and `(wi_id, used)`.
  - **What `<open_points>` reads:** `search_assessments` (pk `item_id`) and `conversation_threads` (`conversation_id, map_id, angle_seq`).
  - **The WI-2 → WI-1 link** goes in the existing `metadata` jsonb.
  - **The `WI-1` link in the web** resolves through the existing `workspace_items.wi_seq` (migration 052).
  - **When a column would be needed:** only if we later query "which reports completed which" at scale. Not needed now.
- WI-2's `workspace_items.metadata` gains:
  - `supplements: [item_id, …]`, the reports it completed (D13);
  - `supplement: {chain, graded: {g1, g2, g3}, carried: [ref_id…], points: [ids]}`, for monitoring.

  Written where the report's metadata is written today (`agent_search/publisher.py`, near `metadata.gaps`).
- **Masking.** `content_md`, sub-query texts and thread rows are stored REAL. Encode them with `encode_active` when assembling, and persist new mappings **before** any LLM reads them, the same way `_load_prior_search_summaries` does. Corpus text inside `ura_json` is public; check at build time whether `ura_json` sub-query texts are stored real or encoded.
- **Flags:**
  - `SUPPLEMENTARY_SEARCH_ENABLED` (bool, default off) and `SUPPLEMENTARY_SEARCH_USERS` (csv of user_ids) in `shared/config.py`;
  - `agents/utils/supplementary_flags.py::supplementary_enabled(user_id)`, a copy of `agents/utils/search_assessor_flags.py`;
  - the first values are the two `SEARCH_ASSESSOR_USERS` accounts (D19);
  - with the flag off, the planner, expander and aggregator prompts, `_PRIOR_SEARCH_LIMIT`, and the prior_coverage header are all unchanged.

---

## 11. Validation before any deploy

**Replay** the follow-up turns of the 5 candidate conversations (`agents_reports/followup_search/candidates_2026-12-12.md`, including `0db9eb47` WI-6/WI-7) through a local harness: planner decision → bundle → retrieval → aggregator, **without publishing**. Compare against the reports those turns actually produced.

| Measure | Target |
|---|---|
| Earlier sub-queries repeated (judged by legal point, not text) | well below today's ~48% |
| Sources searched again that could have been carried | ≈ 0 |
| Settled points re-answered at length | none; reminders instead |
| The WI-6/WI-7 flip | stated openly, with the reason |
| Aggregator input tokens, cost, time | reported per turn against the original turn |
| The planner's `supplements` / `completion_points` choices | checked by hand on each turn |

A blind pairwise judge compares the new report against the original. The report goes to `agents_reports/followup_search/replay_<date>.md`, and the owner reviews it before any deploy.

---

## 12. Files

**New: `agents/deep_search_v4/supplementary/`**
- `models.py`: `CompletionBundle`, `GradedSubQuery`, `CarriedSource`, `PriorReport`, `CompletionBrief`
- `chain.py`: alias → item_id, chain within the last 5, «بحث شامل» children
- `load.py`: content_md (picked reports) and ura_json / reranker_runs / references (whole chain) (batched queries; `user_id` + `conversation_id` filters, because service_role bypasses RLS)
- `grade.py`: citation marks, cited-in-chain, G1/G2/G3, guards, display order
- `carry.py`: candidates, dedupe, order, ceiling, `inject_carried`
- `render.py`: `<open_points>`, `<completion>`, `<prior_reports>`, `<completion_focus>`; strip refs and file chips
- `tests/`

**New:** `agents/utils/supplementary_flags.py`.

**Changed:**
- `shared/config.py`: the 2 settings
- `agents/orchestrator.py`: `_PRIOR_SEARCH_LIMIT` for flagged users; load threads and assessments for `<open_points>`; build the bundle after the decision; fall back on failure
- `agents/deep_search_v4/planner/models.py`, `prompts.py`, `deps.py`, `runner.py`: fields, validator, `<open_points>`, chain marker, prompt section
- `agents/deep_search_v4/orchestrator.py`: deps carry the bundle; `<completion>` per expander; `inject_carried` after `pin_article_40`; `prior_reports` on `AggregatorInput`
- `agents/deep_search_v4/reg_compliance_search/prompts.py`, `loop.py`, `models.py`, and `case_search/prompts.py`, `loop.py`: the `completion` argument, the section, the rule
- `agents/deep_search_v4/aggregator/models.py`, `prompts.py`, `runner.py`: `prior_reports`, `with_completion`, version
- `agents/utils/prior_coverage.py`: the `completion=True` header
- `agents/agent_search/publisher.py`, or wherever the report's metadata is written: `supplements` / `supplement`

**Web (§8.3):**
- `frontend/components/chat/MarkdownRenderer.tsx`: the `wiLinks` option
- `frontend/components/workspace/ArtifactPreview.tsx` / `AgentSearchViewer.tsx`: build the map and the open handler, then pass them in
- a unit test for the pattern

**Unchanged:** the router, the analyzer's logic, the rerankers, the sector picker, the assessor, mobile, the database.

---

## 13. Tests

- **Grade boundaries:**

  | kept | cited | group |
  |---|---|---|
  | 0 | – | G1 |
  | 1 | 0 | G1 |
  | 2 | 1 | G1 |
  | 2 | 2 | G2 |
  | 3 | 2 | G2 |
  | 3 | 1 | G3 |
  | 7 | 0 | G3 |

  Also: a source cited only by a later chain report counts as cited; `articles` is skipped; a sub-query over 1,000 characters is skipped; `sufficient` is ignored.
- **Citation parser:** `[3]`, `[3,14]`, `[3، 14]` and `[ 3 ]` count; `[F3·S7]`, `[1446]` (a year) and markdown links do not. Check how the current reference-count code treats out-of-range numbers and match it.
- **Carry:** order, ceiling 20, cited sources excluded, dedupe across reports and against fresh results, typed rebuild for each domain, appended at the end of its tier, origin recorded in the bundle.
- **Chain:** follows within the last 5; stops outside them; guarded against cycles; «بحث شامل» children resolved.
- **Planner validator:** unknown aliases dropped; caps; points cleared when `supplements` is empty; cleared on a «بحث شامل»; cleared with the flag off.
- **Flag off = byte-identical:**
  - the decider prompt;
  - the expander user messages;
  - every aggregator prompt (`aggregator/tests/test_prompts_mode_body_identity.py`);
  - the prior_coverage header;
  - `_PRIOR_SEARCH_LIMIT` = 10.
- **Masking:** encoded at assembly, mappings persisted before the LLM reads them.
- **Fallback:** a load error gives an ordinary search plus a log line.
- **CI:** add the new suite to the durable CI whitelist (`reference_ci_durable_suites`).

---

## 14. Build order (owner OK at every ship step)

| # | Scope | Ships to |
|---|---|---|
| 1 | `supplementary/` (chain, load, grade, carry, render) + flags + tests. Pure code, not wired in. | nothing |
| 2 | Planner: fields, validator, `<open_points>`, prompt section, limit of 5. Flag-gated. | nothing |
| 3 | Wiring: expander section and rule, URA injection, aggregator input and rules, prior_coverage header, WI metadata. | nothing |
| 4 | Local replay (§11), report, owner review. Fix and repeat until the owner is satisfied. | nothing |
| 4b | Web: `WI-<n>` as a dark-green link (§8.3). It can be built alongside 1–4. | everyone (harmless) |
| 5 | Deploy with the flag on for the 2 test accounts. Warn first: a master push kills searches that are running (`project_redeploy_kills_inflight_searches`). Then live checks in the test accounts: one attachment follow-up, one sheet answer, one thread not yet discussed. | test accounts |
| 6 | The owner decides on a wider rollout. Users without the assessor get no `<open_points>`; the planner's brief carries the focus (D11). **Done 12-13: everyone** (`SUPPLEMENTARY_SEARCH_USERS=""`). | owner's call |

Build on a branch off master. The local `C:\Programming\LUNA_AI` checkout is a dirty mobile branch with unrelated edits in the same agent files, so don't build there.

---

## 15. Open items

- **E:** the rest of the owner's aggregator list ("2. t…"). §8.2 is complete without it.
- **[P] details**, to be confirmed or changed before step 1:
  - points are picked by id and rendered verbatim;
  - the thread linked to an answered sheet question is pre-marked;
  - "cited" counts across the whole chain;
  - carried sources go at the end of their tier;
  - the 1,000-character sub-query guard;
  - at most 60 earlier sub-query lines per expander;
  - at most 8 points;
  - any failure falls back to an ordinary search.
- **Not in this plan:** a marker on the WI-2 card in the web or mobile UI (for example «يكمّل WI-1»); the router acting on threads (`search_assessor_threads.md` §10); the 5-summary limit for users outside the flag.

---

## 16. Risks

| Risk | Guard |
|---|---|
| **The planner picks the wrong earlier report**, so irrelevant text reaches the aggregator. | At most 2 reports; the validator; checked by hand in the replay; fall back to an ordinary search. |
| **The aggregator names a card it was not given** (`WI-9`). | The alias check logs it; the web links only cards that exist. |
| **The aggregator re-answers settled ground anyway**, so the delta is lost. | Rules 1–3; measured in the replay. |
| **Aggregator input grows** (prior report median ~7.7k characters, plus up to 20 sources). | The ceiling; tokens and cost measured per turn in the replay; G2 skips cut expander sub-queries. |
| **The reliance proxy is crude**: an `[n]` mark is not proof of legal reliance. | It is the owner's rule (D9: "assume answered"); the expanders may still re-open a G2 point on new facts. |
| **Corrupted or huge sub-queries** reach the expanders. | The 1,000-character guard. |
| **A masking leak** through prior report text. | Encode at assembly; masking test. |
| **The planner schema changes for everyone.** | Per-user output type if the agent is built per call (§4.2). |
| **Only 13% of conversations have threads** (98/726 over 30 days), and assessments exist only for the test accounts. | No gate (D11): the completion works from the reports and their sub-queries alone. |

---

## 17. Evidence (2026-12-12/13)

**Sub-query grades** (14 days, 437 reports, 5,726 sub-queries):

| Group | Share | Regulations | Cases |
|---|---|---|---|
| G1 | 13% (kept 0: 4%; kept 1–2 with ≤1 cited: 9%) | 18% | 1% |
| G2 | 71% | | |
| G3 | 16% | 7% | 37% |

**Carried sources:**
- 3,519 distinct candidates, 680 of them high relevance;
- across the 274 reports that have any: median 9.5 per report, p90 27, max 59;
- 56 reports exceed 20;
- 163 of 437 reports have nothing to carry.

**Data quality:**
- Recycling: 27% of the sources cited in later reports had already been cited earlier in the same conversation (30 days).
- Joins: `reranker_runs` → `retrieval_artifacts` → report: 100%. Kept `ref_id` → `workspace_item_references.item_id`: 100%, except `articles`.
- The reranker's `reasoning` is empty on all ~30k kept items. `sufficient` is TRUE on all ~10k sub-queries since 11-20.

**Sizes:**
- report `content_md`: median 7.7k characters, p90 12.1k (1,174 reports, 30 days);
- `summary`: median 2.0k characters.

**Threads:**
- angle maps exist in 98 of 726 conversations with a search (30 days), and in 55 of 237 with 2+ searches;
- the assessor has 5 assessments and 7 thread rows live.
