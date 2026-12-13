# «افتح …» — outputs only, «البحث العميق», cited files + threads

**Status:** BUILDING 2026-12-13 (owner: "u can start building, quick searches does appear, web and mobile,
the rest as u told"). Worktree `C:\Programming\LUNA_AI_sources`, branch `feat/sources-outputs-only` off
origin/master `5e0df64`. Design readback (11-29): https://claude.ai/artifact/PYEXej1wmKg1QxuQWwmWht

Web (`frontend/`) AND mobile (`mobile/`). No backend, agent or DB change: `messages.artifact_ids` stays as
stored (the router reads it).

## Shared rule — `frontend/lib/contracts/source-outputs.ts` (DONE, 9 tests)

- `isOutputCard`: outputs = `agent_search` (quick search «نتيجة البحث», «بحث عميق» = `legal_synthesis`,
  «بحث شامل» = `extended_synthesis`) + `agent_writing` (every draft). NOT outputs: `pinned_texts`, `note`
  (memo, statute_package), `attachment`, `convo_context`, `references`.
- `orderSourceIds(ownIds, referencedIds, lookup|null)`: outputs only; «البحث الشامل» first (this turn or
  earlier), then this turn's other outputs, then earlier outputs. A reply with NO output keeps every card
  (Q1). `lookup === null` (conversation card list still loading) → `[]` (button held back, no 2→1 jump).
- `citedSourceFiles(rowsPerOutput)`: distinct cited files from each output's `GET /workspace/{id}/file-refs`
  rows; deleted (`available:false`) dropped; first-seen order; `section_count` (0 = whole document).
- `SOURCE_OUTPUTS_AR`: «من مستنداتك», `sections(n)` («قسم واحد / قسمان / 3 أقسام / 13 قسماً /
  المستند كاملاً»), `threads(n)` («الخيوط — 7 خيوط»), `moreSources` (▾ aria-label).

## Owner decisions

| | Decision |
|---|---|
| Q1 | A reply with no output keeps today's button(s). |
| Q2 | **Quick-search results DO appear** (owner 12-13 — overrides the 11-29 default). |
| Q3 | A «بحث شامل» run that ends with no merged answer: open its FIRST report at `done`. |
| Q4 | **Web AND mobile** (owner 12-13). |
| Q5 | Files group = only files the listed outputs CITE (file refs), not every attachment. |
| Q6 | One output + ≥1 cited file → split button: label opens the answer, ▾ opens the list. |
| Q7 | Public share / blog pages keep «تحليل قانوني»; rename in-app only. |

## 1. The button under an answer

- List = `orderSourceIds(artifact_ids, referenced_item_ids, lookup)`. Citation `[n]` clicks keep using the
  UNFILTERED own ids.
- 1 output, no cited files → single green button «افتح البحث العميق WI-4» (as today, renamed).
- 1 output + cited files → split button (same green; ▾ segment opens the list).
- ≥2 outputs → ~~«افتح المصادر (n)» menu~~ **owner 12-13: no «افتح المصادر» button anywhere.** Later the same day: **the split button for ALL answers** — one output or many, writer drafts included (no plain single button). The split button again: the label names and opens the FIRST output («افتح البحث الشامل WI-7» on a «بحث شامل», since the merged answer is listed first), the ▾ opens the list of every output + «من مستنداتك» + «الخيوط».
- Menu rows: title, a small kind label («بحث شامل» / «بحث عميق» / «نتيجة البحث» / «مسودة» …), WI badge.
- Below a separator: «من مستنداتك» group, one MAUVE row per cited file (title · `sections(n)` · WI badge) →
  opens that attachment in «المخرجات» › «الملفات». Then one «الخيوط» row (two-dot mark: mauve + sky, the
  «الخيوط» for/against pair — never a sky fill) when any cited file has threads (paid plans only; free users
  get no row) → opens «المخرجات» › «الملفات» › «الخيوط». Two files sharing one map = one row.
- Tour anchor `data-tour="artifact-chip"` stays on the button.

## 2. Rename «التحليل القانوني» → «البحث العميق»

Answer button: «افتح البحث العميق». Card pill in «المخرجات»: «بحث عميق». Stored subtype stays
`legal_synthesis`. Share/blog pages keep «تحليل قانوني» (Q7).

## 3. «بحث شامل» run and the panel (web desktop; mobile only if the app auto-opens today)

Reports are filed into «المخرجات» as they land but never open the panel. The merged answer
(`extended_synthesis`) opens it as today (full page, chat share, sidebar fold). Ordinary deep search and
the writer keep opening their card. Q3: no merged answer by `done` → open the first report then.

## Verification

Web: `cd frontend && npx tsc --noEmit`, `next lint`, all `*.test.ts` via tsx. Mobile: `npx tsc --noEmit` +
its tests. Then screenshots (web) before shipping.
