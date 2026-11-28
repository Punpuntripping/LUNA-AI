# 10 — Mobile ↔ web parity (as the test account sees it), 2026-11-28

Owner 2026-11-28: "update it all, use multiple agents, the app should reflect what's in the test account for now."
Gating stays SERVER-side (`*_USERS` flags) — the app renders whatever the backend sends. No backend changes.
Worktree `C:\Programming\LUNA_AI_mobile_parity`, branch `feat/mobile-web-parity` (= `feat/mobile-phase4b-iap` + `git merge origin/master` @ d08e87a).
Paths: `fe/` = `frontend/`, `mo/` = `mobile/`. Rules: `mobile/CLAUDE.md` (app mirrors web, no extras; phone layout = web's phone / `max-md` layout; Arabic copy COPIED from web, never retyped; Latin digits; logical start/end props; `AppText` only; `npx expo install` for deps).
Everything below is JS-only → OTA-able to builds 4f81dbf7 (iOS) / 0653c769 (Android) as long as `mo/package.json` native deps and `mo/app.json` plugins don't change. **No new native module.** Fonts load at runtime via `useFonts` (`mo/app/_layout.tsx`) → a new .ttf asset is OTA-safe.

## Gap table

| # | Feature | Web | Data / contract | Mobile today | Size | Gating |
|---|---|---|---|---|---|---|
| 1 | Deep-search StageCard redesign (2 rows 3+2, per-cell fill bars, one-word cells, StageNote, Kawkab Mono `font-code`, summary chip) | `fe/components/chat/StageCard.tsx`, `DeepSearchProgress.tsx`, `DeepSearchSummaryChip.tsx`, `fe/lib/progress-stages.ts` | `agent_progress` (`stage`, `text`, `data.sources/queries/searches`) | Partial — old single bar + 5-step list in `mo/src/components/chat/DeepSearchProgress.tsx` | M | everyone |
| 2 | «بحث شامل» 6-stage card (3+3, «دمج المصادر» derived client-side) | same + `isMerging`, `EXTENDED_STEPS` | `data.searches`, `NO_MERGE_TEXT_AR` | Partial — title/note only | S | test |
| 3 | «تجهيز المستندات» FilesProgress card | `FilesProgress.tsx`; `MessageList.tsx:637-657`; chat-store `setExtractingDocuments` | `ocr_progress {phase, stage}` (`OcrStage` in contracts) | None — `run-send.ts` ignores `ocr_progress` | M | everyone |
| 4 | Early reports | `use-chat.ts:905-917` | | DONE | | |
| 5 | Renames «بحث شامل»/«بحث عميق» | | | DONE | | |
| 6 | Plan card + budget modes + «بحث عادي» | `PlanCard.tsx` | `contracts/extended-plan.ts` | DONE | | |
| 7 | «الملفات» page + file viewer (summary, sections, owner tags/filter, «قدّمه», original, hide) | `fe/app/files/page.tsx`, `[itemId]/page.tsx`; `fe/components/files/{FilesPage,FileCard,FileViewer,FileSections,FileTypePill,file-type-style}`; `fe/hooks/use-files.ts` | `GET /files/status`, `/files`, `/files/{id}`, `DELETE /files/{id}`; `contracts/files.ts` | None | L | everyone |
| 8 | Sidebar row «الملفات» | `fe/components/sidebar/Sidebar.tsx:149-160` | `status.enabled` | None | S | everyone |
| 9 | Pane «المخرجات» tabs «العناصر (n)» \| «الملفات (n)», file cards, attachment → file viewer | `WorkspacePane.tsx:132-260,495-515`; `PaneFileList.tsx` | items + `GET /files/{item_id}` | None — `WorkspaceScreen.tsx` single list «مساحة العمل» | M | everyone |
| 10 | Reattach advice | `ReattachAdvice.tsx`, `AttachmentRenderer` | `reattach_advised` | None | S | everyone |
| 11 | Attach from «الملفات» via composer «+» | `ComposerPlusMenu.tsx:163-323`; `ChatInput.tsx:895-990` | `POST …/workspace/attachments/from-file`; `searchLibraryFiles` | None | M | everyone |
| 12 | Same-file popup | `FileMatchDialog.tsx`, `use-file-match-queue.ts` | `POST /files/match`; `FILE_MATCH_OPTIONS`, `planMatchedUpload` | None | M | everyone (same conversation) |
| 13 | «الخيوط» (switch, list per conversation, `/files/angles/<id>`, row map, cards, gaps, client line, section popup) | `fe/components/files/angles/*`; `fe/app/files/angles/[mapId]` | `GET /files/angle-maps[?conversation_id]`, `/files/angle-maps/{id}`; `status.angle_maps`; `contracts/angles.ts` | None | L | everyone (paid users' files) |
| 14 | «الإحالات» under sections + in «الخيوط» popup; pinned-texts card moves to «الملفات» | `PinnedTexts.tsx`, `FileSections`, `AngleSectionDialog`, `WorkspacePane:140-153` | `sections[].pinned_texts`, `status.pinned_texts` | Partial | S | test |
| 15 | Completion-search card | | | DONE | | |
| 16 | Merged extended-search WI (`extended_synthesis`: «نقاط القوة والضعف», «ما حُسم بين البحوث», «ما لم يُحسم بعد», «أوجه لم تُبحث», child reports) | `AgentSearchViewer.tsx:89+`, `ExtendedSynthesisSections.tsx`, `SUBTYPE_LABEL`, `MessageBubble.tsx:823` | `contracts/extended-synthesis.ts` | Partial — plain report, label «بحث» | M | test |
| 17 | Analyzer inline refs `[n]` popup | `QuoteRefMarker.tsx`; `MessageBubble.tsx:213-225,336` | `metadata.quote_refs`; `contracts/quote-refs.ts` | None | S | everyone |
| 18 | «مبدأ قضائي» refs | | | DONE | | |
| 19 | OCR notices under the reply | `MessageBubble.tsx:203-207,563` | `metadata.ocr_notices` | None | S | everyone |
| 20 | OCR page-budget line on the attachment chip | `AttachmentUploadCard.tsx`, `fe/lib/ocr-budget.ts` | usage + PDF page estimate | None | M | everyone |
| 21 | Paid-only refusals (writer / sources / PDF-Word) | `fe/lib/paid-features.ts`, QuotaBanner, `QuotaUpgradeDialog paidFeature`, ExportMenu lock, `PaidLockedReferences` | SSE `paid_feature_gated`; `/auth/me paid_features`; `paid_locked_count`; 403 `PAID_PLAN_REQUIRED` | None | M | free/marketing |
| 22 | Pro Plus shown correctly | `fe/lib/pricing.ts` | `pro_plus`, `plan_name_ar` | Partial — `subscription-model.ts:19` non-renewing, `:85` offers upgrade | S | everyone |
| 25 | «من مستنداتك» file refs `[F3·S7]` chips + list + section dialog | `fe/components/workspace/FileRefChip.tsx`, `FileRefList.tsx`, `FileRefSectionDialog.tsx`, `fe/lib/markdown/remark-file-refs.ts`, `fe/hooks/use-workspace-item-file-refs.ts`, `AgentSearchViewer.tsx`, `ArtifactPreview.tsx`, `MarkdownRenderer.tsx` | `contracts/file-refs.ts`; `GET /workspace/{id}/file-refs` (see `fe/lib/api.ts`) | None — raw tags shown | M | test (d08e87a) |

Not for the phone: full page / 25% chat / refs grid / sidebar fold (desktop-only on web). No frontend change: attachment agent, one planner, resume fix.

## Unknown events don't crash (verified)
`contracts/sse-parser.ts` `parseSSEData`/`toTypedSSEEvent` return null; `mo/src/api/sse-reader.ts:82` skips; `run-send.ts` `default: return false`; workspace-model drops unknown kinds; subtype falls back to kind label.

## Work packages (each agent owns ONLY its files; anything else → report it, don't edit)

**P0 Foundation (first, alone; the ONLY package that edits `frontend/lib/contracts/`).**
Contracts (additive): `progress-stages.ts` (copy of `fe/lib/progress-stages.ts` + test + README row "web keeps its own copy", like `placeholder.ts`); `errors.ts` + `"PAID_PLAN_REQUIRED"`; `payments.ts` `PaywallReason` + `"paid_feature"`; `files.ts` + `plainArticleText()` (from `PinnedTexts.tsx:17`).
Mobile shared: NEW `mo/src/api/files.ts` (all `/files*` calls, `attachFromFile`, `/workspace/{id}/file-refs`), NEW `mo/src/files/use-files.ts` (status w/ FEATURE_OFF guard, list/detail/hide/match/angle-map/file-refs hooks), NEW `mo/src/files/copy.ts` (web files + angles copy), NEW `mo/src/components/files/PinnedTexts.tsx`; EDIT `mo/src/chat/stream-store.ts` + `run-send.ts` (`ocr_progress` → extracting slice + selector; `paid_feature_gated` → new ChatNotice kind; `extended` on summary), `mo/src/components/Icon.tsx` (files / pin / threads glyphs + any glyph A–G will need), `mo/app/(app)/_layout.tsx` (register `files/index`, `files/[itemId]`, `files/angles/[mapId]` with placeholder screens that B/C fill), `mo/src/api/errors.ts` (Arabic `PAID_PLAN_REQUIRED`), `workspace-model.ts` labels for `extended_synthesis` («بحث شامل»/«البحث الشامل»).

**WP-A Stage cards (#1–3).** NEW `StageCard.tsx`, `FilesProgress.tsx`; rewrite `DeepSearchProgress.tsx` (+ summary chip); `Thinking.tsx`; `mo/src/chat/deep-search-progress.ts`; `mo/src/theme/fonts.ts` + `typography.ts`; NEW `mo/assets/fonts/kawkab-mono/*.ttf` (OFL — upstream github.com/aiaf/kawkab-mono release, or convert `fe/app/fonts/kawkab-mono/*.woff2` with fontTools; keep the OFL licence file).
**WP-B «الملفات» (#7–10, 14).** `mo/src/components/files/**` except `PinnedTexts.tsx` and `angles/`; `mo/app/(app)/files/index.tsx`, `[itemId].tsx`; `WorkspaceScreen.tsx`, `WorkspaceItemScreen.tsx`, `AttachmentViewer.tsx`, `WorkspaceCard.tsx`, `workspace-model.ts` (after P0), `use-workspace.ts`; the sidebar file (row «الملفات»).
**WP-C «الخيوط» (#13, 14 popup).** `mo/src/components/files/angles/**`, `mo/app/(app)/files/angles/[mapId].tsx`. Exports `FilesViewSwitch`, `AnglesStack({maps, error})`, `AngleMapGroups()` for integration.
**WP-D Composer (#11, 12, 20).** `Composer.tsx`, `composer/AttachSheet.tsx`, `composer/AttachmentChips.tsx`, NEW `composer/LibraryFileSheet.tsx`, `FileMatchSheet.tsx`, `mo/src/attachments/**`. Never propose a `reattach_advised` file.
**WP-E Answer surfaces (#16, 17, 19).** `ArtifactBody.tsx`, NEW `artifact/ExtendedSynthesis.tsx`, `ArtifactSheet.tsx`, `AssistantBody.tsx`, NEW `chat/QuoteRefSheet.tsx`. Copy via `withQuoteRefs`; child-report card opens `/workspace/item/<id>`.
**WP-F Paid gates + Pro Plus (#21, 22).** `NoticeBanner.tsx`, `notice-upgrade.ts`, `action-bar.ts`, `WorkspaceItemActionBar.tsx`, `use-output-actions.ts`, `export-file.ts`, `use-artifact.ts`, NEW `artifact/PaidLockedReferences.tsx`, NEW `mo/src/purchases/paid-features.ts`, `mo/src/components/source/*`, `subscription-model.ts`, `catalog.ts`, `paywall/*`.
**WP-G File refs (#25).** NEW `mo/src/components/file-refs/**` (chip, list, section sheet) + NEW `mo/src/lib/markdown/` file-ref plugin/tokenizer helper. Exposes components; mounting inside `ArtifactBody`/markdown renderer happens at Integration (or coordinate: WP-E owns `ArtifactBody.tsx`).
**I Integration (last, sequential).** Mount C in B's `/files` + pane tab; F's `PaidLockedReferences` + G's file-ref chips/list in E's `ArtifactBody`/markdown; `ChatScreen.tsx` and root `mo/app/_layout.tsx` edits if any; `tsc`, `npm run lint`, `npm test`; @mobile-qa on enterprise@rayhanai.com. OTA publish = owner's call.

## Defaults chosen (owner may override)
- Phone auto-open of new items: keep the app's current behaviour (pre-existing; web phone doesn't auto-open).
- «الملفات» row: top of the app sidebar, like the web sidebar row.
- Not ported: free-trial claim flow, «تغيير الباقة» PlanChangeDialog (store-billed plans change in the store).
- BLOCKED (owner): Pro Plus as an in-app product — `backend/app/services/store_purchase_service.py:119-137,2100` maps only pro/max; ASC/Play/RevenueCat products don't exist.

## P0 interface (BUILT, commit 0d334e6) — consume, don't edit
- `@contracts`: `progress-stages.ts` (`StepStatus`, `fillPercent(status, stageMs, expectedMs)`, `SearchStep`, `DEEP_STEPS`, `EXTENDED_STEPS`, `NO_MERGE_TEXT_AR`, `isMerging`, `searchStepStatus`, `activeSearchStep`, `FILE_STEPS`, `fileStepStatus`); `files.ts` `plainArticleText`, `AttachFromFileRequest`; `ErrorCode` `"PAID_PLAN_REQUIRED"`; `PaywallReason` `"paid_feature"`.
- `mobile/src/api/files.ts`: `getFilesStatus`, `listLibraryFiles`, `getLibraryFile(itemId)`, `hideLibraryFile(itemId)`, `matchLibraryFile(body)`, `listAngleMaps(conversationId?)`, `getAngleMap(mapId)`, `attachFromFile(conversationId, fileId)` (fileId = `file.file_id ?? file.item_id`), `listFileRefs(itemId)`, `getFileRefSection(itemId, refId)`.
- `mobile/src/files/use-files.ts` (web hook names): `useFilesStatus(): {enabled, settled, angleMaps, pinnedTexts}`, `useFilesEnabled()`, `useLibraryFiles({enabled?})`, `useLibraryFile(itemId?)`, `useHideLibraryFile()` (optimistic), `useFileMatch()`, `useAngleMapList(conversationId?)`, `useAngleMaps(mapIds)` (full maps), `useAngleMap(mapId?)`, `useWorkspaceItemFileRefs(itemId?)`, `useFileRefSection(itemId?, ref)`, `isFileRefGone(err)` (410); `fileKeys`, `workspaceItemFileRefKeys` (also `mobile/src/files/keys.ts`). FEATURE_OFF as web (any /files → «الملفات» off; angle-map call → «الخيوط» off). Pure rules `mobile/src/files/status.ts`; routes `mobile/src/files/hrefs.ts` `filesHref()`, `libraryFileHref(id)`, `angleMapHref(id)`.
- Copy: `mobile/src/files/copy.ts` `FILES_COPY`, `ANGLES_COPY`, `FILES_INLINE_COPY` (verbatim from web). Component `mobile/src/components/files/PinnedTexts.tsx` `<PinnedTexts pins onExpand? style? />`.
- Stream: `ChatNotice` kind `{kind:"paid_feature_gated"; info: SSEPaidFeatureGated}` (NoticeBanner/notice-upgrade already handle it: Arabic line + «عرض الباقات», reason `paid_feature`). `ocr_progress`: `useExtracting(conversationId)` → `{step, startedAt, stageStarts} | null`, `useIsExtracting(conversationId)`, `selectExtracting(s,id)`; rules `mobile/src/chat/extracting.ts`. Sealed summary has `extended: boolean` (`deep-search-progress.ts`).
- `mobile/src/api/errors.ts`: `isPaidPlanRequiredError(err)`, `MSG_PAID_PLAN_REQUIRED`.
- `workspace-model.ts`: labels for `extended_synthesis` + `pinned_texts` subtype; pane attachment cards: `workspaceAttachmentCardModel(item, {extracting: useIsExtracting(conversationId)})`.
- `Icon.tsx` new: files, upload, document, section, documents, sections, scanText, fileCheck, pin, threads, mapPin, conversations, warning, expandAll, collapseAll, expand, collapse, chevronUp, chevronBack, shieldCheck, bolt.
- Routes registered (placeholders): `mobile/app/(app)/files/index.tsx`, `files/[itemId].tsx`, `files/angles/[mapId].tsx`.
- Left: WP-F add `"paid_feature"` to `PAYWALL_REASONS` (`mobile/src/purchases/catalog.ts`); WP-D port web `use-file-match-queue` on `useFileMatch` + `fileMatchRequestFor`, invalidate `workspaceKeys.byConversation` after `attachFromFile`, `fileKeys.list()` after match cleanup.

## File ownership clarifications (2026-11-28)
- WP-G owns `mobile/src/components/markdown/**` (file-ref `[F3·S7]` tokens). WP-E's inline `[n]` quote refs go through `AssistantBody.tsx`'s existing `[n]` tap path; if WP-E needs a markdown change → report it for Integration.
- Sidebar = `mobile/src/components/sidebar/Sidebar.tsx` (WP-B). Composer = `mobile/src/components/chat/Composer.tsx` + `mobile/src/components/chat/composer/**` (WP-D). Attachments lib = `mobile/src/attachments/**` (WP-D).
- `ChatScreen.tsx`, `MessageRow.tsx`, root `mobile/app/_layout.tsx`, `mobile/app/(app)/_layout.tsx`, `Icon.tsx`, contracts, `mobile/src/api/**`, `mobile/src/files/**`, `stream-store.ts`, `run-send.ts` = Integration only (report needed changes).
