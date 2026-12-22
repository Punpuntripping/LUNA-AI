# `lib/contracts` — code shared by web and mobile

This folder is imported by two apps:

| App | Import path | Bundler |
|---|---|---|
| Web (`frontend/`, Next.js) | `@/lib/contracts` | Next / webpack |
| Mobile (`mobile/`, Expo) | `@contracts` / `@contracts/<file>` | Metro (via `watchFolders`) |

Anything placed here must compile and run unchanged in **both**.

## Rules

1. **Pure TypeScript only.** Types, constants, enums, and pure functions (no side effects at import time).
2. **No React, no Next.** No `react`, `next/*`, `react-native`, JSX, hooks, or components.
3. **No platform globals.** No `window`, `document`, `localStorage`, `sessionStorage`, `navigator`, DOM types, or Node built-ins (`fs`, `path`, `process`, `Buffer`).
4. **No imports from outside this folder** — with one exception: `import type` from a module that itself follows these rules. Never import runtime code from `@/lib/...`, `@/components/...`, etc. (the `@/` alias means different things in each app).
5. **No third-party packages.** The two apps have separate `node_modules`; a package here would have to exist (at a compatible version) in both.
6. Use relative imports between files in this folder (`./types`), never `@/` aliases.
7. A breaking change to a contract must be made in one commit that updates both apps, and bump `CONTRACTS_VERSION` in `index.ts`.

## Verifying

```bash
cd frontend && npx tsc --noEmit
cd mobile && npx tsc --noEmit
```

## Tests

Pure helpers have `node:test` files in `__tests__/` (no runner is installed in
either app; `tsx` comes via npx):

```bash
cd frontend && npx tsx --test lib/contracts/__tests__/*.test.ts lib/__tests__/contracts-parsers-equivalence.test.ts
```

The zod-equivalence test lives outside this folder because it imports zod.
Tests may use Node APIs (`node:test`, `TextDecoder`); the modules may not.

## What lives here

| File | Contents | Web keeps importing from |
|---|---|---|
| `auth.ts` | `User`, `AuthTokens`, `AuthResponse` (moved) + native auth bodies (`SignupRequest`, `SignupResponse`, `OtpRequestResponse`, …) + `ProfessionGroupKey`, `ProfessionAnswer`, `UpdateProfessionRequest`/`Response` (`PATCH /auth/profession`, added) | `@/types` (re-export; the profession types are not used by the web yet) |
| `app-config.ts` | `AppConfig` (`GET /app/config`), `AppPlatform`, `APP_HEADERS` | — (native only) |
| `errors.ts` | `ErrorCode` union (mirror of `backend/app/errors.py`, incl. `PAID_PLAN_REQUIRED` — 403 paid-only feature, added), `ApiErrorEnvelope` | — |
| `legal.ts` | `LEGAL_VERSION`, `LEGAL_ROUTES`, `AGENT_OUTPUT_DISCLAIMER_AR` (moved) | `@/lib/legal`, `@/components/workspace/AgentOutputDisclaimer` (re-export) |
| `numerals.ts` | `AR_NUM_LOCALE`, `AR_DATE_LOCALE`, `toLatinDigits` (moved) + `arNumber`, `arResetDate` (moved from gate-copy) | `@/lib/format/numerals`, `@/lib/library/gate-copy` (re-export) |
| `agents.ts` | `AgentFamily`, `WorkspaceItem*`, `UploadInitResponse` (moved) + `CreateNoteRequest`, `CreateReferenceRequest`, `UpdateVisibilityRequest`, `WorkspaceFileUrlResponse` (added, identical shapes) | `@/types` (re-export; the added four are still declared by the web itself) |
| `conversations.ts` | `ConversationSummary`, `ConversationDetail`, list/create shapes (moved) + `DemoKey`, `DEMO_KEYS`, `isDemoKey`, `conversationDemoKey` (added — `demo_key`, shamil_demo_tour.md) | `@/types` (re-export) |
| `messages.ts` | `Message`, `MessageMetadata`, `NextStep`, `TemplateUsed`, `MessageListResponse` (incl. `run_active`), `SendMessagePayload` (moved) | `@/types` (re-export) |
| `references.ts` | `Reference`, `SourceView`, `ReferenceSourceResponse`, unlock/balance shapes (moved) | `@/types` (re-export) |
| `sse.ts` | every SSE payload (moved) + `SSEError`, `SSEHeartbeat`, `SSEAgentSelected`, `SSEDeepSearchGated` (added — deep-search plan gate, migration 197), `SSEExtraUsage` (added — yearly «الاستخدام الإضافي»), `SSEEventMap`, `SSEEventName`, `SSE_EVENT_NAMES` (28), `isSSEEventName` | `@/types` (re-export) |
| `sse-parser.ts` | `createSSEParser` (feed/end), `parseSSEData` (never throws), `toTypedSSEEvent` | — (native only) |
| `utf8.ts` | `createUtf8Decoder` — streaming UTF-8 fallback (WHATWG-exact) | — (native only) |
| `markdown/plain-text.ts`, `markdown/images.ts`, `markdown/streaming.ts` | `markdownToPlainText` (النسخ لناجز), `stripMarkdownImages`, `splitStreamingContent` (moved) | `@/lib/markdown/*` (re-export) |
| `follow-up-questions.ts` | «أسئلة المتابعة» sheet (search_assessor_threads.md §15): `FollowUpQuestion`, `FollowUpAnswer`, SSE `follow_up_questions` / `follow_up_questions_pending`, GET/PATCH questions shapes, `FOLLOW_UP_SHEET_FEATURE`, `FOLLOW_UP_COPY`, `parseFollowUpQuestions`, `buildFollowUpReply` («السؤال من ريحان: …» / «الجواب من المستخدم: …» per answer; was «س/ج»), `FOLLOW_UP_QUESTION_LABEL` / `FOLLOW_UP_ANSWER_LABEL` / `followUpReplyBlock` / `FOLLOW_UP_REPLY_SEPARATOR` (the frame a length budget sets aside), `toQuestionAnswers`, `answerAttachmentIds` | — (added) |
| `next-steps.ts`, `templates-used.ts` | zod-free `parseNextSteps` / `parseTemplatesUsed` (URL check injectable) | `@/lib/next-steps`, `@/lib/templates-used` (re-export / wrap) |
| `citations.ts` | `CITATION_RE`, `toAsciiDigits`, `splitCitations`, `linkifyCitations` | — (web keeps its remark plugin) |
| `placeholder.ts` | `PLACEHOLDER_MAX_AGE_MS`, `placeholderPollMs`, `isDeadPlaceholder` | — (web keeps its own copy in use-messages / MessageList) |
| `progress-stages.ts` | Stage cards (deep search / «بحث شامل» / «تجهيز المستندات»): `StepStatus`, `fillPercent`, `SearchStep`, `DEEP_STEPS`, `EXTENDED_STEPS`, `NO_MERGE_TEXT_AR`, `isMerging`, `searchStepStatus`, `activeSearchStep`, `FILE_STEPS`, `fileStepStatus` (copied, not moved) | — (web keeps its own copy in `@/lib/progress-stages`) |
| `share.ts` | `ShareDraftResponse`, `ShareArtifactRequest`, `ShareArtifactResponse`, `UpdateWorkspaceItemRequest`, `ExportFormat`, `ExportDocumentRequest` (added, not moved — identical shapes) | — (web still declares its own in `@/types` / `@/lib/api`) |
| `templates.ts`, `blogs.ts`, `preferences.ts` | composer «+» extras: `UserTemplate`, `TemplateListResponse`, `PendingTemplate`, `withTemplateDirective` (the `استخدم القالب: «…»` line) · `MyBlogItem`, `BlogItemResponse`, `extractBlogToken`, `planBlogQueue`, `MAX_BLOG_CHIPS` · `DetailLevel`, `DETAIL_LEVEL_OPTIONS`, `coerceDetailLevel`, `/preferences` shapes incl. `profession_reask_done` (added, not moved — identical to the web's) | — (web keeps its own in `@/types`, ChatInput, ComposerPlusMenu, DetailLevelToggle) |
| `payments.ts` | In-app purchases (Phase 4b): `AppStore`, `ManagedBy`, `AppPurchaseKind`, `AppStoreOffer`, `AppOffersResponse` (`GET /payments/app-offers`), `SubscriptionState` (`GET /payments/subscription`, `POST /payments/app-sync`), `PaywallReason` (incl. `paid_feature`) — types only, added. `app-config.ts` gained `iap_enabled?`. Yearly (additive): `BillingTerm`, `SubscriptionState.billing_term?` / `renewal_billing_term?` / `yearly_renewal_price_sar?` | `@/types` keeps its own `SubscriptionState` (adds `managed_by` / `store_billing_issue` from here) |
| `push.ts` | `AppPushTokenRequest`, `AppPushTokenDeleteRequest` (`/push/app-token`), `TurnReadyPushData` (`data.conversation_id` of the «إجابتك جاهزة» push) — types only, added | — (native only; web push stays in `@/lib/push`) |
| `reference-labels.ts`, `references-copy.ts` | `referenceLabel`, `referenceCopyLabel`, `referenceLibraryExitLabel`, `officialUrl`, `appendReferencesForCopy`, … (moved) | `@/components/workspace/ReferencePanel` (re-export) |
| `library-refusal.ts` | `parseRefusal`, `refusalCardCopy(input, ctas)` — CTAs are a parameter (the app must never point at web pricing) | `@/lib/library/full-content`, `@/lib/library/gate-copy` (re-export / wrap) |
| `files.ts` | «الملفات» (`.claude/plans/my_files.md` §11): `LibraryFile`, `LibraryFileListResponse`, `LibraryFileDetail`, `FileSection`, `FileMatch*` wire types (added) + `FILE_TYPE_LABELS` / `FILE_TYPE_GROUP_LABELS`, `arrangeLibraryFiles` (the >6-files-in-2+-types grouping rule), `searchLibraryFiles`, `fileTypeChips`, `formatPageCount`, `formatFileCount`, `formatSectionPages`, `formatFileDate`, `FILE_TYPE_FAMILY` / `fileTypeFamily` (five tint families), `workspaceAttachmentCardModel` (incl. the `pending` state), `groupSectionsByDocument`, `FILE_MATCH_OPTIONS` / `fileMatchQuestionText` (the same-file approval), `AttachFromFileRequest` (`POST …/workspace/attachments/from-file`), `plainArticleText` («الإحالات» wording; web keeps its own copy in `components/files/PinnedTexts.tsx`) — plus `WorkspaceItem.summary_preview` in `agents.ts` | — (new) |
| `wi-preview.ts` | WI preview lock (`.claude/plans/wi_preview_lock.md`): `WI_PREVIEW_COPY` (THE wall copy, both apps), `WI_PREVIEW_LEGACY_SUFFIX`, `isWiPreviewLocked`, `wiPreviewVisibleContent`, `wiPreviewShownPct`, `wiPreviewHiddenRefsLine`, `WorkspaceItemReferencesResponse` (added) — plus `WorkspaceItem.preview` / `WorkspaceItemPreview` in `agents.ts` | — (new) |
| `extended-plan.ts` | «بحث شامل» plan card (`extended_search.md` §4.4): `ExtendedPlanCard` (`metadata.extended_plan`), `PlanChoicePayload` (`SendMessagePayload.plan_choice`), `parseExtendedPlan`, `PLAN_SIDES_AR`, `PLAN_CARD_AR` (THE card copy, both apps), `planSearches` / `planSearchLineAr` / `planCostLineAr` / `planCheaperLineAr` / `planButtonLabelAr` / `planPointsAr`, `planCardView` + `planStatusLineAr` (active / locked / outcome rules) — plus `SSEAgentProgressData.searches` in `sse.ts` | — (new; web `components/chat/PlanCard.tsx`) |
| `extended-synthesis.ts` | «بحث شامل» merged answer — an `agent_search` item with `metadata.subtype = "extended_synthesis"`: `ExtendedSynthesis` + `parseExtendedSynthesis` (lenient, never throws), `EXTENDED_SYNTHESIS_AR` (THE view copy), `EXTENDED_ANGLE_STATE_LABELS`, `EXTENDED_CONFIDENCE_LABELS`, `extendedBoard` (scoreboard rows + the «نقاط قوتك» / «نقاط الخصم» split), `isClientAngle` / `isOpponentAngle`, `extendedMetaPartsAr`, `extendedReportSideAr` | — (new; web `components/workspace/ExtendedSynthesisSections.tsx`) |
| `file-refs.ts` | «من مستنداتك» — the report citing the user's file sections (`[F1·S7]` / `[F1]` — the file's WI number + the section number, aggregator_file_refs.md): `FileRefRow`, `WorkspaceItemFileRefsResponse`, `FileRefSectionResponse`, `FILE_REF_GONE_AR`, `FILE_REF_TAG_RE`, `canonicalFileRef` / `parseFileRef` / `formatFileRef` (mirror `shared/workspace/file_refs.py`), `findFileRefTags`, `fileRefTextLabel`, `fileRefsToText`, `stripFileRefTags`, `orderFileRefs` | — (new; web `lib/markdown/remark-file-refs.ts`, `components/workspace/FileRef*.tsx`) |
| `draft-threads.ts` | «المسودات» as threads (`.claude/plans/writer_lead_drafts.md` §3.6–3.7): `isThreadDraft`, `groupDraftThreads`, `draftPosition`, `basedOnDraftNo`, `SSEWriterProgress` + `writerProgressLine`, `DRAFT_COPY` (THE copy, both apps) — over the four optional draft fields of `WorkspaceItem` in `agents.ts`; «أسئلة الكاتب» (`WriterRequest`, `WRITER_QUESTIONS_COPY`, `buildWriterReply`…) live in `follow-up-questions.ts` | — (new; web `components/workspace/DraftThreadCard.tsx`, `DraftBar.tsx`) |

Moved files are re-exported from their old web paths so no web consumer changed.
A new backend
`ErrorCode` member must be added to `errors.ts` in the same change.
