# Editor summarize + length counting

Status: BUILDING on `feat/editor-summarize` (worktree `C:\Programming\LUNA_AI_editor_summarize`, from master `90409cf`). Nothing committed or deployed.

## Why (convo ad44b0d2, user c5beb343, 2026-12-16)

The user asked four times to shorten one memo (WI 284a4235, 21,013 chars). Each request went to the **writer** as a full rewrite (2–4 min each, a new item each time), and the writer cannot count:

| msg | user | result (measured) |
|---|---|---|
| 37 | «اختصرها ل٥٠٠٠ كلمة» | 16,188 chars / 2,738 words |
| 39 | «هل هذه ٥٠٠٠ كلمة؟ هذي ١٢٠٠٠» | rewrote AGAIN, claimed «2500 كلمة» (real: 2,798 words, 16,542 chars) |
| 41 | «عفوا ٥٠٠٠ حرف» | 4,680 chars |
| 43 | «اختصرتها جدا جدا… ولا تشتغل بالديباجة والشكلية» | 4,966 chars, ~1,800 of them formal (title, case table, intro, requests, attachments) → ~3,150 for the arguments |

## Owner decisions (2026-12-16)

- **D1** Give the artifact editor a tool that counts words / characters, so «under 5k characters» is met exactly.
- **D2** The router sends «لخصها» (and shortening to a length) to the editor, not the writer.
- **D3** The result is a **new copy**; the original stays untouched.
- **D4** «حرف» = characters of the text as the user copies it from the page (markdown symbols removed), **spaces included**.
- **D5** Two requests:
  - summary **without** a length → **keep** the formal parts (الديباجة، المقدمة، بيانات القضية، الطلبات، المرفقات), condense the facts and arguments;
  - summary **with** a length → **cut** the formal parts; the whole budget goes to facts and arguments.
- **D6** No length given → the editor decides how short; the reply states before/after counts.
- «الدفوع الشكلية» (سابقة الأوان، عدم الاختصاص، انعدام الصفة…) are ARGUMENTS, never "formal parts".

## Shape

### Counting — `agents/artifact_editor/length.py` (pure)
- `plain_text(md)`: the text as copied from the rendered page — heading `#`, emphasis `** __ ~~ *`, inline code ticks, blockquote `>`, bullet `- * +`, table pipes + separator rows, horizontal rules, HTML comments and link syntax removed; ordered-list numbers kept; spaces inside a line collapsed; a paragraph break counts as one newline.
- `measure(md)` → words, chars (with spaces, D4), chars without spaces.
- `section_lengths(md)` → per `#` heading.
- `length_report(md, target_chars=, target_words=)` → the text the tools return (totals, per section, and over/under the target with the 90–100 % band).

### Count tool — `count_length(text=None, target_chars=None, target_words=None)`
On both agents. No `text` → counts the working document (the edited document in edit mode, the current draft in summary mode, the original before any draft). Counts are taken in the run's encoded space (masking keeps lengths).

### Edit mode (today's `editor_agent`)
Unchanged except: `count_length` registered; limits 4/5 → 6/8 requests/tool calls so it can count; `edit_supabase_md` records the edited text on the deps so a later count sees it.

### Summary mode — `agents/artifact_editor/summarize.py`
- Own `Agent` (`summarizer_agent`), same model slot `artifact_editor`, own static prompt (the edit prompt says "do not rewrite"). Stage `artifact_editor.summarize`, family `editing`.
- Tools: `write_draft(content_md)` (the whole shortened document), `edit_draft(edits)` (anchored fixes on the current draft, same matching engine), `count_length`. Every draft tool returns the counts.
- Writing the draft whole (not anchored deletions of the 21k original) keeps the output ~5k chars instead of quoting ~16k chars of old_text.
- Target band: 90–100 % of the number, never over. Target ≥ the original → `no_change`. Pages → 300 words a page (stated in `assumptions`).
- Runner: fetch (same scope + kinds as the editor: `agent_writing`, `note`), encode for masking, run, decode, **insert a new item**: same kind, title «{title} — نسخة مختصرة», source's case_id / agent_family / describe_query, metadata copied + `summarized_from`, `workspace_item_references` rows copied. The original row is never written.
- The before/after counts are appended to the tool return in code (never the model's numbers).

### The length loop (owner 2026-12-16: "the agent can't see the number reliably")
- **D7** The model never judges length: draft → code counts → tool says over / under / within + a budget per section → rewrite or trim → repeat.
- **D8** The loop is enforced by code: an output validator refuses `edited` while the COUNTED draft is outside 90–100 % of the target and sends the numbers back. After 2 refusals the draft is kept and the reply carries «تنبيه: النسخة أطول/أقصر من المطلوب بـN» (computed).
- **D9** The router passes the user's number as tool arguments `target_chars` / `target_words` — pinned in the tool. Code reads it from the text only when both are empty.
- Budgets are given in **words and sentences** as well as characters: the model holds those far better. First-draft plan aims at 80 % of the target.
- Trials (test-account brief 9ecf878d, 16,826 chars, deepseek-flash): «٥٠٠٠ حرف» without budgets → 11k first draft, 8 steps, cut off by the request limit; with char budgets → 7 steps; with word/sentence budgets → 70 s, 6,250 → 4,975 ✓ and 70 s, 4,968 ✓. «لخصها» → 8,974 chars (53 %), formal parts kept, 212 s.
- Limits: 14 requests / 16 tool calls. Stray CJK tokens stripped from `change_summary` (seen once: «ال闭幕»).

### No size → ask (owner 2026-12-16)
- Trace of plain «لخصها» with the loop: 9 rewrites (15.6k → 9.8k of 16.8k), failed at 303 s — no number to stop at.
- **D10** Plain «لخصها» does not summarize yet. `summarize_artifact` with no size (router args empty AND code finds none in `task` or the user's message) measures the document and returns a question for the router to ask («تبغاها 50% من حجمها الحالي؟ …»). Code builds three chips under the reply: 70% / 50% / 30% with ≈ characters on the label. Clicking pastes «لخّصها إلى N% من حجمها الحالي»; the user may also type any size.
- **D11** A share → `target_percent` (router arg; code reads «50%»، «٥٠٪»، «نصف»، «الثلث»، «الربع» as fallback — never «النص», which also means "the text"). Code turns it into characters of the source as copied. A share is NOT a named count → formal parts KEPT (D5 case A), and the same 90–100% loop holds it.
- Size order (`resolve_size`): router chars → words → percent → count in `task` → share in `task` (never the raw user message — see review fixes).
- Chips ride a new `RouterDeps.pending_next_steps` → `RouterRunResult.next_steps` → `_route` emits `next_steps` after the tokens of a direct reply only. Web + app already show chips under any latest assistant reply.
- Shared chip contract: `answer` cap 2 → 3 (`frontend/lib/contracts/next-steps.ts`). Web gets it with the frontend deploy; the app shows the first two (70%, 50%) until its next OTA. Model-written answer chips stay capped at 2 by the Python validator.
- Safety net: a run that still arrives with no size gets the default 50% (the "one draft" net failed in a trace: 9 rewrites, 277 s).
- Speed: first-draft plan 0.65 of the target; after it, cut by deleting whole sentences in ONE `edit_draft` (rewrites cut ~3% each). Traces: 50% → 142 s, 5 steps, 8,395/8,413; «٥٠٠٠ حرف» → 106 s, 4,966.

### Review fixes (independent review 2026-12-16)
- Re-adjust («أطول شوي»): `task` = the NEW words only; no new number → ask again (the earlier size used to be re-pinned).
- Code reads size from `task` only (never the raw message — another document's size); unit words need a word boundary («حرفياً» ≠ count); counts under 100 chars / 10 words ignored; «2.5 ألف» = 2500; a share only as a share OF THE DOCUMENT («50% من حجمها»، «منها»، «نصفها»، «نص حجمها») — bare «15٪» / «نصف المبلغ» / «الربع الأول» are not.
- Chip labels carry no count («50% من حجمها») — «الأولى» maps to the label in history, and a count there would read as a named length.
- The copy's title enters the router's summaries ENCODED (وضع السرية) + mappings persisted.
- A run that breaks after a whole draft exists saves that draft with the length warning (was: «خطأ تقني», draft lost).
- Target ≥ the document's size → `no_change` in code before any model call.
- Pages → `target_words` = pages × 300 (router). A finished summary clears the size chips.
- Known, not fixed: at the 45-item conversation cap the insert fails only after the model run.

### Router — `summarize_artifact(target_wi, task, target_chars=None, target_words=None, target_percent=None)` (in `agents/tool_repository/edit_artifact.py`)
- Same gates as `edit_artifact`: alias map, preview lock, paid-only, hand-back / search-first hiding.
- On success: alias + summary injected into the deps (like `save_memo`), `workspace_item_created` event (card + `messages.artifact_ids`).
- Prompt: «لخصها»، «اختصرها»، «قصّرها»، «اختصرها إلى ٥٠٠٠ حرف» on our written item → `summarize_artifact`; «اختصر»/«قصّر» removed from the writer lists. «طوّل»/«فصّل» stay with the writer. Summarizing an **attachment** stays writer `summary`.

## Not in scope (ask before building)
- Router counting by itself (msg 39 «هل هذه ٥٠٠٠ كلمة؟»): the tool return gives the router real numbers for the next turn, nothing more.
- Summarizing search reports (`agent_search`): refused as today.
- Mobile: nothing (backend only; the card is a normal `workspace_item_created`).

## Rollout
No migration. Owner OK before commit → push to master (redeploy kills in-flight searches — check first) → live test on the test account with this convo's memo.
