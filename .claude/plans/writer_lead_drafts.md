# The writer planner owns all writing, and «المسودات» becomes threads

Status: APPROVED TO BUILD, 2026-12-22 (branch `feat/writer-lead-drafts`; nothing goes live without the owner). Read against `origin/master` 1da99e6.
Approved mock-up: https://claude.ai/artifact/9XSm34f9V37QbdWXJHLV8s

## 1. Why

In conversation `3ed7b3f3` a lawyer asked for changes to one memo over two days. Rayhan
replaced the full memo with one section, lost sections across rewrites, deleted the earlier
versions, and then gave false explanations of where they went. No agent owned the document
from one message to the next.

Measured in production on 2026-12-22 (read only):

| Fact | Count |
|---|---|
| Drafts replaced by a rewrite, all time | 336, all deleted, none still visible |
| Most replaced drafts in one conversation | 15 |
| Most items any conversation would hold if none were deleted | 30 (the cap is 45) |
| Good memos replaced by the "could not generate" text | 4 found |

## 2. What the owner decided

1. The router has priority unless the planner holds the conversation. The planner holds from
   the first writing task, keeps holding after delivery, and releases when a message is not
   about writing or a written document.
2. The planner does all writing work: small change, summary, rewrite, expansion, a separate
   section, explaining a document, and opening an earlier draft.
3. Summary or small change = next draft in the same thread. Rewrite, expansion or "only this
   section" = a new writer with the old document and its research as context, in a new thread.
4. Nothing is overwritten or deleted by an agent. Editing by hand still saves over the open draft.
5. A change applies to the draft open on screen. If none is open: the latest draft of the last
   document discussed, and ask only if unclear.
6. A brand-new document keeps the plan approval, straight away. Up to 3 questions come before the
   plan only when an unanswered question is pivotal to the document. Rewrites and edits have no plan.
7. Before a summary, rewrite or expansion the writer asks up to 3 questions with choices taken
   from the document. It can reuse the search's unanswered questions. Questions are labelled by owner.
8. The writer waits about 10 minutes. After that nothing is written and the questions stay open.
9. No check of the finished draft, by AI or by code. An expansion may lightly adjust other sections.
10. Several writers only when the message asks for several documents or versions.
11. The two safety fixes ship with this work, not before it. Website first, app later.
12. The planner runs on DeepSeek V4.1. The masked-numbers problem is handled elsewhere: keep it out.

## 3. How it works

### 3.1 Threads (database)

Migration 257 (check the next free number at build time) adds to `workspace_items`:

| Column | Meaning |
|---|---|
| `draft_thread_id uuid` | the thread; equals the first draft's `item_id` |
| `draft_no int` | 1, 2, 3 in order of creation |
| `based_on_item_id uuid` | the draft it was built from; may be in another thread |
| `change_label text` | what changed, e.g. «ملخّصة إلى النصف» |

- Only for `kind='agent_writing'`. Unique index on (`draft_thread_id`, `draft_no`).
- Numbers are assigned in one database function, so two writes cannot take the same number.
- Backfill: every live `agent_writing` row becomes draft 1 of its own thread.
- The 45-item cap counts a thread once. Change `enforce_artifact_cap()` first, then
  `_count_artifact_kinds` in `agents/orchestrator.py`, which holds its own copy.
- `based_on_item_id` has no cascade: deleting a draft must not touch those built on it.

### 3.2 Saving (agents/writer)

- `publisher.py`: remove `_soft_delete_revising`. Publishing always inserts a row, with either
  "next draft of thread X" or "new thread based on Y".
- `runner.py`: when both writer attempts fail, return a failure instead of the placeholder text.
  The planner tells the user, and no document is saved.
- `artifact_editor/agent.py`: apply the same edit batch to a copy and insert it as the next draft.
  Copy the reference rows with `_copy_references`, which the summarizer already has.
- `artifact_editor/summarize.py`: already inserts a copy; put it in the source's thread. Give it
  the user's answers: size, points to keep, points to reduce.
- Rewrites receive the old draft plus the reports in its `metadata.research_item_ids`. Code adds
  these to the package, so it does not depend on the planner remembering them.

### 3.3 The planner (agents/writer_planner)

Model: today's slot `writer_planner_decider` is on `_FLASH` (V4 Flash 0731), not V4.1. Add a slot
`writer_lead` on `_BASETEN_V41_DEFAULT`, the policy of `deep_planner`: V4.1 on Baseten, Wafer as
backup, because planners scored worse on Wafer (notes in `agent_models.py`). The old slot stays
for users without the flag.

Extend the existing agent. `PlannerDecision` gets an `action`:

| `action` | What code runs |
|---|---|
| `write` | 1 or 2 writer jobs, each a new thread |
| `edit` | the editor on one draft |
| `summarize` | the summarizer on one draft |
| `open_draft` | opens the existing draft; writes nothing |
| `answer` | the planner's reply after reading the document |
| `handback` | releases the hold and gives the message to the router |

- Every action names its target draft. Code checks that it belongs to this conversation and user.
- Context gains: a list of threads and drafts (number, change, what it was built on), the draft
  open on screen, the saved notes, and the unanswered search questions.
- `unfold_workspace_item` already reads any live item, so old drafts become readable once they
  are no longer deleted.
- Prompt rules: state what must stay unchanged; never say a version is missing without checking
  the list; ask only when a wrong guess would change or remove content, except the standard
  questions before a summary, rewrite or expansion; never ask what the user already said.
- Paid gate: editor, summarizer and writer stay paid-only, checked in code before each. The
  preview lock keeps applying to reads.
- Two writers run in parallel. If one fails, the other is still saved and the reply says so.

### 3.4 Holding the conversation (agents/orchestrator.py)

New table `writer_sessions`, one row per conversation: `held`, `notes_md` (agreed order,
decisions, removed parts), `last_item_id`, and `pending_request` (request, target draft, time asked).
RLS on, service role writes, same pattern as migration 238.

Order for each message in `_handle_message_inner`:

1. Open plan approval or search pause: as today (`paused_runs`).
2. Answers to writer questions, or «اكتب مباشرة»: the planner, at any time.
3. `held` is true: the planner. It may hand back.
4. Otherwise: the router.

- After a handback the router runs in the same turn. If the router sends it back to writing, the
  planner may not hand back again, so a message cannot bounce.
- Today a handback works only when resuming a pause; a held message needs the same path.
- With the feature on, the router's `edit_artifact` and `summarize_artifact` are hidden, and its
  rules send everything about a written document to writing.

### 3.5 Writer questions

Reuse `conversation_questions`, its sheet and its answer flow. Migration adds:
`asked_by` (`search` default, `writer`), `multi` (several choices allowed), `request_id`.

- New planner tool `ask_writer_questions`: 1–3 questions, up to 3 choices each, or the id of an
  unanswered search question to reuse. One round per request, enforced in code.
- A reused search question keeps its row and owner; answering it closes it for both.
- **The 10 minutes need no waiting process.** The turn ends when the questions are shown.
  `pending_request.asked_at` decides who gets a *typed* message: the planner within 10 minutes,
  the router after. Answering from the sheet always starts the writing, even the next day.
- The planner starts a fresh run from the saved request plus the answers, not a stored run. This
  survives deploys and the 24-hour expiry of `paused_runs`.
- `record_answers` parks every open question on any new message. That stays: a parked writer
  question is still answerable from «الأسئلة المعلقة».
- `GET /questions` returns writer questions only to clients that ask for them, and the send declares
  `client_features: ["writer_questions"]`. A client with only
  `follow_up_sheet` (the app) gets them in its ordinary sheet; with neither, as plain text.
- Owner, 2026-12-23: same settings as the search's questions. The sheet sends the same message,
  «السؤال من ريحان: …» / «الجواب من المستخدم: …», whoever asked.

### 3.5b Answered questions reach the planner and the writer in full (owner, 2026-12-22)

Gap today: the planner sees an answer only inside the chat history, so after the conversation is
compacted it gets a summary of it. The writer never gets the answer: it works from the planner's
`intent_ar` and `plan_md`. A long answer loses its conditions on the way.

- Load every `answered` row of `conversation_questions` for the conversation, search and writer
  alike, from the table and not from the chat. Compaction then cannot remove it.
- New block `<answered_questions>` for the planner AND the writer: who asked, the question, the
  choices offered, the choice picked, the user's own words, names of attached files, date.
  The planner also gets `why_open`. Nothing is cut or reworded.
- Prompt rule: an answer often says more than was asked (facts, deadlines, what to stress, wording
  to avoid). Use every part of it. Later statements win over earlier ones. If two parts truly
  conflict and it changes the document, ask.
- Do not ask again what an answer already settles.
- Encoded with the active codec before any model reads it. Reads filter on user and conversation.
- If a very long conversation needs a bound, drop whole oldest answers from the block and leave a
  line saying so; never shorten one.

### 3.6 API

- `SendMessageRequest`: optional `open_item_id` (ownership checked) and `writer_choice` (`write_now`).
- `WorkspaceItemResponse`: the four thread fields, optional.
- Item events carry the thread fields, so the card updates live.

### 3.7 Website

| File | Change |
|---|---|
| `WorkspaceList.tsx`, new `DraftThreadCard.tsx` | one card per thread, earlier drafts hanging behind |
| `WorkspaceItemViewer.tsx`, `NoteEditor.tsx` | draft bar: «المسودة 2 من 3», back and forward, «مبنية على», notice on an earlier draft |
| `FollowUpQuestionsSheet.tsx`, `FollowUpDock.tsx` | «أسئلة الكاتب» header, several choices, «اكتب مباشرة», reused search question tag |
| `ChatInput.tsx`, `use-chat.ts` | «طلبك على: …», send `open_item_id`, save pending hand edits before sending |
| `lib/contracts/*` | thread and question fields, shared with the app |

- On a phone the open draft covers the chat, so the message box and questions appear inside it.
- Keep edit, share, copy, PDF and rating on every draft. The mock-up left them out.
- Deleting removes only the draft shown. The thread's other drafts stay.

### 3.8 What routers and planners read

Earlier drafts now stay in the conversation, so context would grow with each change. List the
latest draft of each thread with its summary, and earlier drafts as one short line each. Apply in
`agents/router/context.py`, `list_workspace_items` and `writer_planner_context.py`.

## 4. Build order

One release behind `WRITER_LEAD_ENABLED` and a `WRITER_LEAD_USERS` test list, as with earlier features.

1. Masked numbers are out of scope: do not change how existing titles and notes are saved. Only the
   NEW text fields (`change_label`, `notes_md`, questions, `pending_request`) must store real values,
   through the existing `decode_for_persist`. That other fix also edits `publisher.py`, so keep
   changes there small.
2. Migration, cap function, backfill. Additive; safe before the code.
3. Saving: threads, no deletion, no failure document, editor inserts a draft.
4. Planner actions, context and prompt. Multiple writers.
5. `writer_sessions`, message order, router changes.
6. Writer questions.
7. Website, matching the approved mock-up.
8. Tests (section 5), then test users, then everyone.
9. The app: same design by OTA update.

With the flag off, rewrites behave as today, including deletion, per decision 11.

## 5. Tests that must pass

Replay the lawyer's conversation with invented data:

1. "Only give me the reply about the 212,000" → a new thread; the full memo is untouched.
2. "The one before last" → opens the real draft; no rewriting.
3. "Move the articles and shorten one part" → nothing else is removed.
4. "Expand the million section" → a new thread; the old memo is intact.
5. Go back to draft 1 and ask for a change → built from draft 1, not from the summary.
6. "Summarize to 50%" → no question about size.
7. A legal question after delivery → reaches the router in the same turn.
8. Questions ignored for 10 minutes, then a new message → router; answered later → writing starts.
9. Both writer attempts fail → no document; the old one is intact.
10. "Write a memo and a letter" → two threads; one failing does not lose the other.
11. Another user's `open_item_id` → ignored.
12. Today's app: every draft opens, and writer questions open in its question sheet.

13. A long answer with several instructions (use all the arguments, file before a date, avoid harsh
    wording, stress one point) → reaches planner and writer word for word, also after compaction,
    and the document follows each instruction.

Run 1–6 and 13 several times each on the production writer model, since prompt behaviour varies.

## 6. Risks

- **Delay and cost.** While the planner holds, each message costs a planner call first, and a
  handback adds the router call. Measure both on test users before opening to everyone.
- **Expansion can still change a figure** elsewhere, as happened with 212,000. Accepted in
  decision 9; the earlier draft remains.
- **Today's app** will list each draft as its own card until step 9.
- **Deploying** stops searches in progress. Choose a quiet time.
- **Two long writers in one turn** may approach the pipeline time limit. Check the limit in step 4.

## 7. Not included

- Restoring the 336 old drafts, including the lawyer's two (WI-58, WI-61). The text still exists.
  Owner said no on 2026-12-22.
- The masked-numbers leak (another session has it).
- Misread files and the strategy debate from the same conversation.

## Added 2026-12-23 (owner)

- Rewriting one section is an edit: next draft of the same document, the other sections word for word. Expanding it with new arguments or research is still a new writer.
- A draft that is edited or summarized keeps its own numbers, dates and names. When the user gave another value later, the reply names both and offers to update it everywhere.
- Length, tone and what-to-keep answers belong to the request they were asked for. Facts in answers still reach every writing task in full.
- A plan put by the old planner before the switch is finished by the old planner.
- On for every user since 2026-12-23. Rollback: `WRITER_LEAD_ENABLED=false`.
- "Only this section" (one or several) = an exact copy cut by code into a new document (`copy_section`), no questions; the writer takes it only when the user asks for a change to it.
- A summary has no parts that always stay (title, case details, signature): it follows the user's request.
- On a phone the edit/share bar is hidden while the writer's questions are open.
