# The user's files on the analyzer path — plan

Owner, 2026-12-16. Trigger: conversation `4bbf0583-c179-4c60-bab7-e14b3e56ee1e`, turn 2. The user
answered the «أسئلة المتابعة» panel and attached a PDF (1,154 characters of text). The router
emitted `CheckPriorReports` (router.py rule for panel answers), the artifact_analyzer ran, could
not read the file (it loads only `kind='agent_search'`), took the file NAME «سداد دين …» as proof
of payment, and answered from the old report. The file was the promissory note itself. No new
deep search ran.

Branch `feat/analyzer-attachments`, worktree `C:\Programming\LUNA_AI_analyzer_files`, from master
`7a58a24`. Nothing committed, applied or deployed without the owner's OK.

## Decisions

| # | Decision |
|---|---|
| D1 | **Gate.** A `CheckPriorReports` turn that would run the analyzer: the files attached to THIS message (`message_attachments` of the user message, the user's `kind='attachment'` items) with more than `NEW_FILE_MAX_CHARS` = 1,000 characters of `content_md` in total → no analyzer, a new deep search with those files attached. A file with no text yet / unreadable counts as over. Code rule in the orchestrator, not a prompt rule. |
| D2 | **Small new files** (≤ 1,000 in total) → the analyzer runs and reads them whole. |
| D3 | **Earlier files.** When a follow-up needs what one of the user's earlier files says (the file a past deep search already used), the router names it in `CheckPriorReports.attached_wis`; the analyzer reads it — whole when small, else an outline plus find / read-section tools reused from `agents/attachment_agent/`. |
| D4 | **File quotes.** The analyzer may quote a file (label `F1`…). Code checks every file quote word for word, like any quote. A file quote states a fact from the user's own document; it never answers a legal point by itself: "sufficient" and "partial" need at least one quote that is not from a file. The reply names it as the user's document, never as a law. |
| D5 | **New facts that change the picture → the analyzer starts the search.** A fact now known that changes the legal picture the report answered — which law or version applies, the remedy route, the kind of party (e.g. a bank vs another creditor), the kind of instrument or claim, the stage of the dispute — makes the verdict `insufficient`, so the deep search starts with the analyzer's handoff. Today `changes_governing_law` only turns `sufficient` into `partial` (an answer plus an offer to search). The field keeps its name (telemetry). |
| D6 | **Labels.** The panel's message reads «السؤال من ريحان: …» / «الجواب من المستخدم: …» per pair instead of «س: …» / «ج: …» (shared contract `buildFollowUpReply` → web deploy + app OTA). Every prompt that explains the panel message explains both forms (old messages and old app builds keep «س/ج»). Not flagged. |
| D7 | **One flag** for D1–D5: `ARTIFACT_ANALYZER_FILES_ENABLED` + `ARTIFACT_ANALYZER_FILES_USERS` (`agents/utils/prior_coverage.py::files_enabled`). Off = today's behaviour, prompts and schemas byte-identical. Rollout: test account first. |
| D8 | The analyzer runs before the deep-search plan gate; a D1 turn now meets that gate (a free user at the limit attaching a >1k file gets the gate, not an answer from the old report). Accepted. |

## Seam (lead, written before the build)

- `shared/config.py`: `ARTIFACT_ANALYZER_FILES_ENABLED`, `ARTIFACT_ANALYZER_FILES_USERS`.
- `agents/utils/prior_coverage.py`: `NEW_FILE_MAX_CHARS = 1_000`, `files_enabled(user_id)`.
- `agents/memory/artifact_analyzer/models.py`: `AnalyzerCall.file_item_ids` — any ids; the analyzer
  keeps only the user's `kind='attachment'` items in this conversation.

## Ownership (parallel build)

- **A — analyzer:** `agents/memory/artifact_analyzer/*`, `agents/responder/prior_report*.py`, new
  `agents/tests/test_artifact_analyzer_files.py`. D2–D5 inside the analyzer, D4 in the reply.
- **B — orchestrator + router:** `agents/orchestrator.py`, `agents/router/router.py`,
  `agents/models.py`, new tests. D1, passing `file_item_ids`, the router's flag-on prompt text for
  D3, the router's panel-answer rule wording for D6.
- **C — labels:** `frontend/lib/contracts/follow-up-questions.ts`, `mobile/src/follow-up/*`, and
  every other prompt / docstring that explains «س/ج» (not router.py, not the analyzer).

## Status

- 2026-12-16: plan written, seam in, build started (3 background agents).
- 2026-12-16: build DONE. A: `artifact_analyzer/files.py` (reuses the attachment agent's
  `load_context`, tools and `locate_quote`), F-label quotes, D4 in `verify.finalize` (file quotes
  never count as the answer), D5 (`picture_changed` → `insufficient`, only file quotes handed on),
  `AnalyzerCall.new_file_item_ids`, reply shows «من مستندك «…»»; 345 tests (47 new). B: gate
  `_load_new_files` / `_files_first` / `artifact_analyzer.files_gate` event in the orchestrator, the
  planner may not send a gated turn back (`analyzer_checked`), router `ANALYZER_FILES_GUIDANCE` (4
  fixed prompts), panel rule wording for everyone; 222 tests (44 new). C: contract exports
  `FOLLOW_UP_QUESTION_LABEL` / `FOLLOW_UP_ANSWER_LABEL` / `followUpReplyBlock`, mobile budget frame,
  prompts in memory writer (+ catalog .md), planner legend, responder legend, history docstring.
  Lead: `.gitignore` re-includes + `ci.yml` for the 3 new test files.
- CI list with CI env and `.env` hidden, one file at a time (4-min cap): 77/82 pass. The 5 others
  fail the same way on clean master 7a58a24: `test_user_files_call_sites` (names
  supplementary/load.py + search_first.py), `extended/test_wiring_planning` factory test,
  `search_assessor` merge-mode test (flaky, 1/8 on master), and TIMEOUTs in
  `test_conversation_memory_router.py` + `test_helper_frame_orchestrator.py`.
- Open for the owner: D4×D11 reading (a gaps-only partial still stands), the `attached_wis` schema
  text still says "Otherwise empty" (flag-on prompt overrides), the analyzer's file load also reads
  «الخيوط» (unused), no live replay of 4bbf0583 yet, mobile labels need an OTA.
