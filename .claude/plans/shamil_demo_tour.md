# «البحث الشامل» demo conversation + 6-step tour — build spec

Owner decisions (2026-11-28):
- A SECOND shared, read-only demo conversation, beside the existing «محادثة تجريبية» (keep both).
- Visible to EVERY account (free included), as a teaser.
- Inside this demo EVERYTHING is open to every viewer: sources, «الأقسام», «الخيوط», file chips, pins, the original PDF — whatever the viewer's plan or feature switches. Fixed public government decision; nothing to meter.
- A 6-step coach-mark tour (compact script below), web only. Mobile gets the shared conversation via `is_demo` (no tour).

Worktree: `C:\Programming\LUNA_AI_shamil_demo`, branch `feat/shamil-demo-tour` from origin/master 6734b80.
NO commits, NO pushes, NO prod writes, NO migrations, NO Railway changes. Local tests only.

## Fixture (prod data, already in place — do not modify)

| What | Id |
|---|---|
| Demo conversation (owner = test account `32c10d30-9d2a-4d50-966a-f397c1e3efae`) | `eec19452-5efc-4953-9587-322c12194342`, title «محادثة تجريبية — البحث الشامل» |
| WI-1 attachment (21 sections, 8 pages) | `a3ca999c-ee69-4104-b544-8f6ac4e15b3b` |
| WI-2 pinned texts | `3f56ab49-47fd-4c4e-ad6f-15fab7d6d3bd` |
| WI-3/4/5 reports (agent_search / legal_synthesis) | `64929c4d-7d0f-4cba-a4eb-b5858eef60b0`, `06e502a6-081d-43f2-b26e-9624854f6879`, `57afacb3-b877-4dcd-8726-af017c35430a` |
| WI-6 merged (agent_search / extended_synthesis) | `c5575468-e83e-4110-bffd-f9f47c2ca1df` |
| Angle map (7 angles) | `5b0b0284-d35c-402f-86c1-58b1f99abde8` |
| Existing demo (unchanged) | conversation `f4804262-da8c-45eb-87c2-911025377d13`, item `ac478719-4897-48ee-a844-30bbb482da27` |

Messages: user «ما هو البحث الشامل؟» → assistant explainer · user + PDF + objection question → plan card (metadata `extended_plan`) → «نفّذ الخطة» → final answer.

## Contract (both sides)

- Conversation payloads (list + detail) keep `is_demo: bool` and gain `demo_key: "workspace" | "shamil" | null`.
  `"workspace"` = the old demo, `"shamil"` = the new one. The web tour picks its script by `demo_key`.
- Sidebar order for a non-owner: «البحث الشامل» demo first, then the old demo, then the user's conversations.

## Backend (`backend/`, `agents/utils/welcome.py`)

Read `backend/app/services/demo_service.py` docstring first — the allowance is READ-ONLY, keyed on hardcoded ids ONLY (never a caller-supplied flag), applied at named read sites, never inside a helper that a write path uses as its ownership gate without re-checking every write caller.

1. `demo_service.py`: a map `DEMO_CONVERSATIONS = {id: key}` with both ids; `is_demo_conversation(id)` = in the map; `demo_key(id)`; keep `DEMO_CONVERSATION_ID` / `DEMO_ITEM_ID` / `is_demo_item` for the old fixture; add `is_demo_row(row)` = `is_demo_item(row["item_id"])` or `is_demo_conversation(row["conversation_id"])` (same rule as `wi_preview_service._is_demo`).
2. `conversation_service`: list prepends EVERY demo the caller doesn't own (fixed order above; `.in_()` over the ids), `total` += that count, `has_more` from the raw count; `_enrich_conversation` sets `is_demo` + `demo_key`; response model (`responses.py` ~134) gains `demo_key`.
3. `workspace_service.get_workspace_item` (~:320/364): a row is readable when the caller owns it OR `is_demo_row(row)` (conversation_id read from the DB row). Re-check EVERY caller that uses it as an ownership gate for a write: update (`_assert_writable` must still refuse), visibility, feedback, `finalize_attachment_upload`, delete, etc. — a non-owner must still be refused on every write. `api/blog.py` ~:499 share refusal → `is_demo_row(item)` and not owner.
4. Workspace list (~:257-274) and item read (~:384-386): for demo rows pass the ROW OWNER's user_id to `overlay_files` / `correct_rows`.
5. References (`api/workspace.py` ~:294-337): demo rows → full references for every viewer (no free-plan `references: []` / paid lock).
6. Source reveal (`api/workspace.py` ~:538-700): load the item FIRST; if `is_demo_row(item)` → free reveal path (no `require_paid_feature`, no metering, no shelf), else the existing path UNCHANGED (incl. `require_paid_feature` first). The demo decision must come only from the DB row (read the metering-bypass warnings at ~:560-700 and keep them true).
7. `api/messages.py` ~:49 free-plan strip of `quote_refs` / `library_links`: not for demo conversations.
8. File refs (`/workspace/{id}/file-refs`, `/file-refs/{ref}/section`) — must work for demo rows (owner's ids inside `file_refs_service`).
9. `GET /workspace/{id}/file` (~:1222): allowed for a demo attachment row (owner decided: the original PDF is open).
10. Files: `GET /files/{item_id}` (`files_service.get_library_file` ~:1156, `_resolve_pointer` ~:568, `_load_one_file` ~:582, `_sections` ~:969, pins ~:152): a demo attachment is built with the OWNER's id (file row, segments, fixes, overrides, pins) and does not depend on the viewer's feature switches (MY_FILES / FILE_PINNED_TEXTS_UI); drop owner-only fields (copies count, hidden-from-library stamp, anything editable).
11. Angle maps (`angle_maps_service.list_angle_maps` ~:476, `get_angle_map` ~:575/595, `_map_out` ~:261, `_item_rows`, `_conversation_title` ~:189, `_add_section_pins` ~:238): `?conversation_id=<demo>` lists the owner's maps of that conversation; a map whose `conversation_id` is a demo is readable by anyone; built with the map owner's id; not gated on the viewer's ANGLE_MAP_UI switch.
12. `agents/utils/welcome.py` ~:258-265: exclude EVERY demo conversation (not only the old id).
13. Tests in `backend/tests/` (follow the existing demo tests — grep `is_demo`): predicates; list order + `demo_key`; item read OK for non-owner + every write still refused; free reveal for a demo row even for a free plan, unchanged path for a normal row; files + angle maps demo branch uses owner id; blog share refused. Add new test files to the CI whitelist (grep `.github/workflows` for the explicit test list). Run the whole touched suites + the CI list locally.

## Web (`frontend/`)

Read `frontend/components/tour/tour-content.ts` (header comments), `TourOverlay.tsx`, `use-tour-anchor.ts`, `stores/tour-store.ts`, `hooks/use-demo-conversation.ts` first.

1. Types: `demo_key` on the conversation type(s) (optional/nullable so older payloads still parse; if the type lives in `frontend/lib/contracts/` it is shared with mobile — keep it backward compatible).
2. Tour engine: scripts by key — `workspace` = today's `TOUR_STEPS` unchanged; `shamil` = the 6 steps below. Auto-start picks the script from the open conversation's `demo_key`; the old tour must never run on the shamil demo and vice versa; replay-on-every-entry behaviour stays as today. The sidebar «جولة» reopen (if any) uses the current conversation's script.
3. New anchors (add to `TOUR_ANCHOR_IDS`, emit `data-tour`): `shamil-sections` (the «الأقسام» block of an opened file view), `shamil-threads` (the threads list in the pane's «الملفات» → «الخيوط»), `shamil-plan-card` (the «بحث شامل — الخطة المقترحة» card in chat), `shamil-board` (the «نقاط القوة والضعف» board of the merged item), `shamil-file-chip` (the FIRST file-ref chip for section 19 inside the merged item). Reuse `composer-add`.
4. New `onEnter` actions (engine-driven navigation, so the user mostly presses «التالي»): open the pane on the conversation's attachment file view (derive the item from the workspace list: kind `attachment`); switch the pane to «الملفات» → «الخيوط»; show the plan card (close the pane below `md`, scroll the card into view); open the merged item (derive: subtype `extended_synthesis`) and scroll to the board; scroll the file chip into view; final step closes the file-ref dialog AND returns to chat (same 220 ms gap rule as `return-to-chat` — read why in the comments). No hardcoded item ids in the frontend.
5. New DOM beat: the file-ref section dialog is open (step 5 advances on it; fallbackClick = `shamil-file-chip`).
6. Demo override: inside a demo conversation treat the files features as ON (`useFilesStatus` enabled / angleMaps / pinnedTexts) so «الملفات», «الخيوط» and pins render for every viewer.
7. Demo inertness: in a demo conversation the plan card's buttons and the follow-up suggestion chips must not send anything (disabled or hidden), like the composer is already replaced by the demo bar.
8. Hiding: «إخفاء» per demo — a list of hidden demo ids instead of the single `demoConversationHidden` boolean; migrate the old boolean to "old demo hidden" so nobody's choice is lost and the new demo still shows.
9. Copy for the shamil script (exact text; Latin digits only; numbers 21 / 7 / 3 / 19 are DATA COUPLING to the fixture — document it in the file header like the existing [6] note):

| # | key | act | anchor | title | body | cta / note |
|---|---|---|---|---|---|---|
| 1 | shamil-sections | المستند | shamil-sections | الأقسام | قبل أي بحث، قرأ ريحان القرار وقسّمه إلى 21 قسماً: لكل قسم عنوانه، وصفحته، وصاحبه — المدعي أو الهيئة أو الدائرة. وكل ما يقوله ريحان بعد ذلك يُحال إلى قسم بعينه. | — |
| 2 | shamil-threads | المستند | shamil-threads | الخيوط | ثم ربط ريحان الأقسام ببعضها في 7 خيوط. كل خيط حجّة تقوم على أقسام من القرار: ما يقوّي موقف موكلك وما يضعفه، والأرقام هي الأقسام التي يقوم عليها. | — |
| 3 | shamil-plan | البحث الشامل | shamil-plan-card | خطة البحث | من الخيوط اقترح ريحان 3 أبحاث عميقة تعمل معاً، كل بحث على زاوية من القضية. وأنت تختار: الخطة كاملة، أو الأوفر، أو بحثاً عادياً. | — |
| 4 | shamil-board | البحث الشامل | shamil-board | تقرير واحد: نقاط القوة والضعف | دمج ريحان الأبحاث الثلاثة في تقرير واحد: نقاط قوتك، ونقاط خصمك وما يجب الرد عليه، وقوة كل وجه. والأبحاث الثلاثة محفوظة أسفل التقرير، تفتح أيّاً منها. | — |
| 5 | shamil-file-chip | مستندك | shamil-file-chip | الربط بمستندك | كل رقم بهذا اللون قسم من مستندك أنت، لا من المكتبة. اضغطه ليفتح لك نص القسم كما ورد في القرار. | cta: «جرّب اضغط 19.» |
| 6 | shamil-composer | مستندك | composer-add | جرّب بمستندك | أرفق حكمك أو أدلتك أو قراراتك من «+»، واطلب بحثاً شاملاً — يقرأها ريحان ويقسّمها ويستخرج خيوطها ثم يبحث فيها. | note: «متاح في باقات الاحترافية، والاحترافية بلس، والقصوى.» |

10. Checks: `npx tsc --noEmit`, `npm run lint`, existing tour/vitest tests + new ones (script selection by `demo_key`, every shamil anchor listed, copy uses Latin digits).

## Rollout switch (owner 2026-11-28: "ship it to the test account")

- `SHAMIL_DEMO_ENABLED` (default false) + `SHAMIL_DEMO_USERS` (comma-separated `users.user_id`; empty = everyone), luna-backend only. `demo_service.demo_shared_with` is the rule; every read site that lets a NON-owner into the «البحث الشامل» demo asks it (sidebar list, conversation detail, messages, workspace list + item probe, reveal exemption, file, angle maps).
- Off: shared with nobody. The owner (the test account) still sees it as their own conversation with `demo_key: "shamil"`, so the demo bar + the 6-step tour run for them. Every other account sees exactly what it saw before.
- Plan gates are lifted in the «البحث الشامل» demo ONLY (`OPEN_DEMO_KEYS`): the original demo keeps the paid-only sources for free plans, as before.
- Rollout to everyone: `SHAMIL_DEMO_ENABLED=true`, `SHAMIL_DEMO_USERS` unset (a variable change restarts luna-backend). To preview the free non-owner view first: `SHAMIL_DEMO_USERS=<test@luna-legal.dev user_id>`.

## Not in scope
Mobile code (it keys on `is_demo` and needs only the backend). Mobile «إخفاء» sending DELETE for a demo (pre-existing 404) — report only.
