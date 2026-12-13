# «البحث التكميلي» — build contract (shared by the build agents)

Plan: `.claude/plans/supplementary_search.md`. This file fixes the **interfaces between the agents** so they can build in parallel. If you need to change an interface, do not change it on your own: write it in your report.

Worktree: `C:\Programming\LUNA_AI_supplementary`, branch `feat/supplementary-search`, off master `0a3f611`.

## Common rules

- **Where to work.** Only in this worktree. Never touch `C:\Programming\LUNA_AI` (a different, dirty branch) or any other worktree.
- **Ownership.** Edit **only the files your brief gives you**. Other agents are editing other files in the same tree right now. If you need a change in a file you don't own, describe it in your report.
- **No outward actions.** No git commit or push, no deploy, no migration, no DB writes. Read-only SQL (Supabase MCP, project `dwgghvxogtwyaxmbgjod`) is allowed only to check data shapes. Test fixtures are synthetic; never copy user text into files.
- **Tests.** Run from the worktree root with `C:\Programming\LUNA_AI\.venv\Scripts\python.exe -m pytest -q -p no:cacheprovider <paths>`. Failures that were already there are listed in `agents_reports/followup_search/baseline_tests_0a3f611.txt`; don't fix those.
- **Flag off = byte-identical.** Every prompt, schema-visible behaviour and limit stays the same. Prove it with a test.
- **House rules:**
  - user-facing text in Arabic;
  - Latin digits;
  - no restating the user's request;
  - comments in the style of the surrounding code;
  - comments explain why, and never narrate the change ("added X").
- **Report.** Write `agents_reports/followup_search/build_<your-letter>.md`: files changed, what you delivered against this contract, test commands and results, deviations, open questions. Keep your final reply short.

## Already in place (written by the lead; don't edit)

- `shared/config.py`: `SUPPLEMENTARY_SEARCH_ENABLED: bool = False`, `SUPPLEMENTARY_SEARCH_USERS: Optional[str] = None`.
- `agents/utils/supplementary_flags.py`: `supplementary_enabled(user_id) -> bool`. Never raises; off on error.

## Changes to the plan made at build time (the lead decided these)

1. **No `carried_from` field on the URA schema.** `ura/schema.py` is not touched: a new field would add `"carried_from": null` to every stored `ura_json`. Carried results keep their original typed class, get `appears_in_sub_queries = []`, and their origins are tracked in `CompletionBundle.carried` and the WI metadata.
2. **The expander rule text lives in each expander's `prompts.py`.** It is a constant, and `build_expander_user_message` wraps it around the data body inside `<completion> … </completion>`. Expander **system** prompts are unchanged.

## Interfaces

### A. Package `agents/deep_search_v4/supplementary/` (Agent A; `open_points.py` belongs to Agent B)

```python
# models.py (dataclasses, no pydantic needed)
ReportRef(item_id: str, wi_seq: int | None, alias: str, title: str, kind: str,
          created_at: str, metadata: dict, is_merged: bool)
GradedSubQuery(item_id: str, report_alias: str, index: int, domain: str, text: str,
               kept: int, cited: int, group: Literal["G1","G2","G3"])
CarriedSource(ref_id: str, relevance: Literal["high","medium"], origin_item_id: str,
              origin_alias: str, origin_sub_query_index: int, kept_by: int,
              result: Any)   # typed URA result rebuilt from the earlier ura_json row
CompletionBundle(picked: list[ReportRef], chain: list[ReportRef],
                 graded: list[GradedSubQuery], carried: list[CarriedSource],
                 prior_reports: list[dict],      # [{"alias","title","body_md"}], picked only, refs stripped, encoded
                 expander_body_reg_md: str | None,   # REVISED: one body per expander side, data only, ESCAPED;
                 expander_body_case_md: str | None,  # same <focus>, own side's earlier sub-queries; the builder adds tags + rules
                 metadata: dict)                 # what goes into WI metadata["supplement"]

# __init__.py exports
build_bundle(supabase, *, user_id: str, conversation_id: str,
             picked_item_ids: list[str], focus_md: str | None) -> CompletionBundle | None
    # Fail-soft: any error → log + None (the caller runs an ordinary search).
    # Encodes REAL text (content_md, sub-query texts) via masking_service, as
    # agents/orchestrator.py::_load_prior_search_summaries does.
inject_carried(ura, carried: list[CarriedSource]) -> list[str]
    # After enrich_ura + pin_article_40. Dedupe by ref_id against fresh results (fresh wins);
    # append at the END of the matching tier; appears_in_sub_queries=[]; returns ref_ids injected.
strip_refs(content_md: str) -> str       # removes [n] / [n,m] / [n، m] marks, [F3·S7] chips, embedded reference section
CEILING = 20; MAX_SUBQUERY_CHARS = 1000; EXPANDER_LINE_CAP = 60; CHAIN_WINDOW = 5
```

`focus_md` is produced by Agent B's `open_points.render_focus(...)` and passed through by the wiring. The bundle puts it at the top of `expander_body_md` under a `<focus>` sub-block, and exposes it unchanged for the aggregator (`metadata["focus_md"]`, or a field if you prefer; document it).

### B. Planner (Agent B)

```python
# planner/models.py — PlannerDecision
supplements: list[str] = []          # "WI-n" aliases, ≤ 2
completion_points: list[str] = []    # "T<n>" / "R<wi_seq>" ids, ≤ 8
supplement_item_ids: list[str] = []  # filled by the runner from `supplements` (like referenced_item_id); never emitted by the model

# planner/deps.py — PlannerDeps
supplementary_on: bool = False
open_points: list = []               # OpenPoint objects from open_points.py
open_point_ids: set[str] | dict      # ids rendered this turn (for the validator)

# agents/deep_search_v4/supplementary/open_points.py (Agent B owns this one file)
load_open_points(supabase, *, user_id, conversation_id, prior_searches) -> list[OpenPoint]
render_open_points(points) -> str | None   # the <open_points> block for the decider
render_focus(points, chosen_ids) -> str | None   # the chosen points' stored text, verbatim, for downstream
```

`agents/orchestrator.py` (Agent B for now):
- the per-user prior-search limit (5 when the flag is on, else 10, with the «بحث شامل» family rule kept);
- loading `open_points` into the planner deps on both the fresh path and the resume path;
- the chain marker on `<prior_searches>`.

### C. Expanders, aggregator, prior_coverage (Agent C)

```python
# reg_compliance_search/prompts.py AND case_search/prompts.py
build_expander_user_message(..., completion_md: str | None = None)
    # None → byte-identical. Set → "<completion>\n{COMPLETION_RULES_AR}\n{completion_md}\n</completion>"
    # outside <context_blocks>.
# Threaded to every expander round:
#   reg  — a `completion_md: str | None = None` field on the reg graph's deps/state, read by ExpanderNode
#   case — run_case_search(..., completion_md: str | None = None) → LoopState.completion_md
# (deep_search_v4/orchestrator.py is NOT yours — the wiring agent passes the value in.)

# aggregator/models.py
class PriorReport(BaseModel): alias: str; title: str; body_md: str
AggregatorInput.prior_reports: list[PriorReport] = []
AggregatorInput.completion_focus_md: str | None = None
# aggregator/prompts.py
COMPLETION_PROMPT_VERSION = "completion-v1"
with_completion(prompt: str) -> str
get_aggregator_prompt(prompt_key, *, file_refs=False, completion=False)
build_aggregator_user_message(...)  # renders <prior_reports> + <completion_focus> before <context_blocks> when set
# aggregator/runner.py
#   completion = bool(agg_input.prior_reports); logs WI-<n> aliases in the output that are not in prior_reports
find_wi_aliases(text) -> list[str]

# agents/utils/prior_coverage.py
render_prior_coverage(handoff, completion: bool = False)   # False → byte-identical
```

### D. Web (Agent D)

- `MarkdownRenderer` gets an optional `wiLinks?: { resolve(seq: number): string | null; open(itemId: string): void }`.
- When it is set, `WI-<n>` (also `WI_<n>`) becomes a dark-green in-app link with the chat link classes. Without it, rendering is unchanged.

### What C delivered (from `build_C.md`)

- **reg:** `RegComplianceLoopState(completion_md=bundle.expander_body_reg_md)`.
- **case:** `run_case_search(..., completion_md=bundle.expander_body_case_md)`.
- **Aggregator:**
  - inputs: `agg_input.prior_reports` (list of `PriorReport`) and `agg_input.completion_focus_md`;
  - the runner picks the completion prompt by itself when `prior_reports` is set (`Agent.override` per run);
  - the span attribute `completion.prompt_version` is E's to set.
- **prior_coverage:** `render_prior_coverage(handoff, completion=True)` at the `PRIOR_COVERAGE_LABEL` block in `deep_search_v4/orchestrator.py`.
- **Prompt language:** the aggregator rules are in English with the Arabic example phrases, matching every other rule block since the language migration.

### E. Wiring (Agent E; runs after A, B and C)

Wires it together:
- `deep_search_v4/orchestrator.py`, `agents/orchestrator.py`;
- the publisher's metadata: `metadata.supplements`, `metadata.supplement`;
- the fallback;
- the end-to-end tests.
