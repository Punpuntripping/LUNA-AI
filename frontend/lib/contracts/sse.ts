// SSE event payloads for `POST /conversations/{id}/messages` — moved verbatim
// from frontend/types/index.ts (the web re-exports them from `@/types`), plus
// the event-name map at the bottom of this file (mobile Phase 2).

import type { AgentFamily, WorkspaceCreator, WorkspaceItemKind } from "./agents";
import type { NextStep, TemplateUsed } from "./messages";
import type { SSEWriterProgress } from "./draft-threads";
import type { SSEFollowUpQuestions, SSEFollowUpQuestionsPending } from "./follow-up-questions";

// ==========================================
// SSE EVENTS
// ==========================================

export interface SSEMessageStart {
  user_message_id: string;
  assistant_message_id: string;
  conversation_id: string;
}

export interface SSEToken {
  text: string;
}

/**
 * Emitted INSTEAD of message_start when a send is rejected because a pipeline
 * is already running for this conversation (per-conversation in-flight dedup —
 * backend message_service `_active_runs`). No new pipeline is started and no
 * duplicate user message is saved. The client drops its optimistic duplicate
 * and lets the existing in-flight assistant message surface on completion.
 */
export interface SSEDuplicate {
  assistant_message_id: string;
  conversation_id: string;
  detail: string;
}

/**
 * Emitted INSTEAD of message_start when the per-user quota gate rejects the
 * send (shared/quota gate fires before OCR + router). The user message is
 * already persisted; no assistant placeholder is created and the stream ends
 * immediately. ``meter`` is which counter tripped ("plan" = account not
 * activated yet), ``period`` is the window ("session" = rolling 5h),
 * ``resets_at`` is ISO-8601 UTC (empty for plan-inactive). ``message_ar`` is
 * a pre-rendered Arabic string the banner can show verbatim. Point limits:
 * 1 USD = 100 points.
 */
export interface SSEQuotaExceeded {
  meter: "ocr" | "ord" | "web" | "plan";
  period: "session" | "daily" | "weekly" | "monthly" | "none";
  used: number;
  limit: number;
  resets_at: string;
  message_ar: string;
  /**
   * The plan the block was enforced against — EFFECTIVE, so an expired paid
   * subscription that fell back reports `"free"`. `null` = no plan assigned
   * (account not activated), which buying a plan does not fix. Optional so a
   * pre-deploy backend that omits the field degrades to the banner rather than
   * mis-triggering.
   *
   * Drives the AUTO-OPENING modal only, which stays free-only — WHAT to offer
   * comes from `upgrade_options`. A full-screen pitch at someone who already
   * paid reads differently than one at a free user.
   */
  plan_id?: string | null;
  /**
   * The plans that would actually unblock this send: purchasable, priced above
   * the user's plan, AND with a strictly higher limit on the window that
   * blocked them — ordered by price, cheapest first.
   *
   * Computed server-side (`shared/quota._upgrade_options`) because the enforced
   * limits live in the `plans` table and `lib/pricing.ts` carries them only as
   * Arabic prose; a client-side ladder would need a second copy of every number
   * to drift against.
   *
   * Empty = there is nothing to sell: `max` is already at the top of the ladder,
   * and an unactivated account (`plan_id: null`) is not fixed by a purchase.
   * Optional so a pre-deploy backend that omits the field degrades to
   * banner-only (a missed upsell, never a pitch that cannot help).
   */
  upgrade_options?: string[];
  /**
   * parallel_conversations plan §2: why the gate refused. `"parallel_reserve"`
   * = the user is NOT out of points — the balance just cannot cover another
   * run alongside the ones already in flight, so the client shows `detail`
   * without the "you've hit your limit" upgrade framing. Absent on older
   * backends (= `"limit"`).
   */
  reason?: "limit" | "parallel_reserve";
  /** Arabic explanation for `reason: "parallel_reserve"` (falls back to `message_ar`). */
  detail?: string;
}

/**
 * SSE `parallel_limit` — the per-plan cap on conversations answering at the
 * same time refused this send (parallel_conversations plan §2). Like
 * `quota_exceeded`, the server persisted nothing.
 */
export interface SSEParallelLimit {
  /** Arabic banner text. */
  detail: string;
  /** The plan's `max_parallel_runs`. */
  limit: number;
  /** Runs of this user already in flight server-side. */
  running: number;
  running_conversation_ids: string[];
  /** `"max"` when upgrading to «القصوى» would raise the cap; else `null`. */
  upgrade_plan: "max" | null;
}

/**
 * SSE `deep_search_gated` — the plan gate refused to START a deep search
 * (migration 197, `.claude/plans/deep_search_plan_gate.md`): free = 1 per 30
 * days + a 2-point floor, basic = a 1-point floor. Unlike `quota_exceeded`
 * the turn IS saved: the Arabic refusal streams as ordinary `token`s and is the
 * persisted assistant message. Arrives after `message_start`, before the
 * tokens. The client keeps the optimistic user message (never drop it here) and
 * may offer the upgrade. Older app builds drop the unknown name and still show
 * the reply.
 */
export interface SSEDeepSearchGated {
  /** `free_limit` = this window's deep searches are used · `low_points` = too
   *  few points left to start one. */
  reason: "free_limit" | "low_points";
  /** EFFECTIVE plan (an expired basic reports `"free"`). */
  plan_id: string | null;
  /** Same contract as `SSEQuotaExceeded.upgrade_options`: plans that would clear
   *  THIS refusal, cheapest first; empty = nothing to sell. */
  upgrade_options: string[];
  /** ISO-8601 UTC — when a new deep search could start without upgrading;
   *  `null` when unknown. */
  resets_at: string | null;
  /** Arabic banner line, shown verbatim. */
  message_ar: string;
}

/**
 * SSE `paid_feature_gated` — a paid-only feature was refused this turn (owner
 * 2026-11-25): `writer` = the planner's plan was shown but the document was
 * not written (or an AI edit was refused). The turn IS saved — the Arabic
 * reply streams as ordinary tokens. Free and marketing_* plans only. Older app
 * builds drop the unknown name and still show the reply.
 */
export interface SSEPaidFeatureGated {
  feature: "writer" | "export" | "sources";
  /** EFFECTIVE plan. */
  plan_id: string | null;
  /** The priced plans, cheapest first. */
  upgrade_options: string[];
  /** Arabic banner line, shown verbatim. */
  message_ar: string;
}

/**
 * SSE `extra_usage` — this send was ADMITTED on «الاستخدام الإضافي»
 * (`.claude/plans/yearly_and_extra_usage.md` §3): the 5-hour session or the
 * weekly window is used up, and the yearly subscriber's extra balance pays for
 * the message instead. Emitted once per such send, after the user message is
 * saved and before the pipeline starts; the turn proceeds normally (keep
 * reading). Older app builds drop the unknown name.
 *
 * Points: 1 USD = 100 points. `remaining_points` / `granted_points` are the
 * balance at admission (before this message's own spend), and may be
 * fractional. `resets_at` = when the used-up window frees up again (ISO UTC),
 * `expires_at` = the earliest expiry among the grants still holding points.
 */
export interface SSEExtraUsage {
  /** The window that was used up. */
  period: "session" | "weekly";
  remaining_points: number;
  granted_points: number;
  expires_at: string | null;
  resets_at: string | null;
}

/**
 * SSE `free_trial_started` — the account's free trial started automatically at
 * this message (migration 253, owner 2026-12-16): any account that may take the
 * trial gets it at its first message, web or app — 3 days, or 7 for legal /
 * specialist / entrepreneur. Sent once, right after `message_start`; the send
 * itself is unaffected. The app shows the Arabic line; the web ignores it (no
 * case in use-chat). Older app builds drop the unknown name.
 */
export interface SSEFreeTrialStarted {
  /** The trial plan (`marketing_lawyer_3` or `marketing_lawyer_7`). */
  plan_id: string | null;
  /** ISO-8601 UTC — when the trial ends (back to free). */
  expires_at: string | null;
  days: number;
  /** Arabic banner line, shown verbatim. */
  message_ar: string;
}

export interface SSEDone {
  message_id: string;
  usage: {
    prompt_tokens: number;
    completion_tokens: number;
  };
  /**
   * Window B Tasks 5–7: workspace_items produced by the agent run that
   * authored this assistant message. Echoed on the live `done` event so the
   * chip + clickable [n] citations light up immediately, without waiting for
   * the next messages-list refetch. ``null`` when the turn produced no
   * artifact (mock RAG, Q&A, paused agent_question, etc).
   */
  artifact_ids?: string[] | null;
  /**
   * Window B Tasks 5–7: workspace_items the planner referenced instead of
   * publishing a new card (Phase E build_artifact=False branch). Drives the
   * "راجع البطاقة السابقة" chip.
   */
  referenced_item_ids?: string[] | null;
}

// ==========================================
// SSE EVENTS (Agent)
// ==========================================

export interface SSEAgentRunStarted {
  agent_family: AgentFamily;
  subtype?: string | null;
}

/**
 * deep_search_progress_bar plan — the four ordered stages of a deep_search
 * run, plus the terminal ``done`` marker that carries the run totals for the
 * collapsed summary chip.
 *
 * ``done`` is NOT a step: the tracker renders four steps
 * (planning → searching → aggregating → writing) and treats ``done`` as
 * "all four complete".
 */
export type DeepSearchStage =
  | "planning"
  | "searching"
  | "evaluating"
  | "aggregating"
  | "writing"
  | "done";

/**
 * Optional evidence payload on an ``agent_progress`` event. EVERY key is
 * optional — a phase-boundary event may carry counts while a lifecycle event
 * carries none, so consumers must treat a missing key as "unchanged", never
 * as zero.
 */
export interface SSEAgentProgressData {
  /** Cumulative retrieved/kept results so far. */
  sources?: number;
  /** Sub-queries the planner generated. */
  queries?: number;
  /** Planner-picked sectors. */
  sectors?: string[];
  /** Which executor phase just finished. */
  phase?: "reg_compliance" | "case";
  confidence?: number;
  elapsed_s?: number;
  /**
   * «بحث شامل» only: the parallel searches of the run — how many in all and
   * how many have finished. Absent on an ordinary deep search.
   */
  searches?: { total: number; done: number };
}

/**
 * ``event: agent_progress`` — the live staged-progress event emitted by the
 * deep_search branch of the orchestrator (planner-level only; the reg /
 * compliance / case executor loops stay batched). Drives
 * ``DeepSearchProgress``; the terminal ``stage: "done"`` event seals
 * ``chat-store.deepSearchSummaries[assistant_message_id]``.
 */
export interface SSEAgentProgress {
  stage: DeepSearchStage;
  /** Arabic detail line for the active stage. */
  text?: string | null;
  data?: SSEAgentProgressData | null;
}

/**
 * ``event: status`` — free-text Arabic progress line. The backend has emitted
 * these from ~50 call sites all along (batch-flushed just before the answer
 * tokens); the frontend now consumes them to populate the expanded log of the
 * deep_search summary chip. Ignored when no deep_search run is in flight.
 */
export interface SSEStatus {
  text: string;
}

/**
 * Which step before the answer is running (extended_search.md D34), in order:
 * ``extracting`` (OCR) → ``summarizing`` (the summary) → ``arranging`` (the
 * segmenter) → ``organizing`` (the citation pins) → ``threads`` (the angle map,
 * «الخيوط»). A step that does not run for this user or file is skipped.
 */
export type OcrStage =
  | "extracting"
  | "summarizing"
  | "arranging"
  | "organizing"
  | "threads";

/**
 * ``event: ocr_progress`` — the steps on the user's files before the answer
 * (plans ocr_page_budget.md, extended_search.md D34). ``extracting``: a step is
 * running — ``stage`` says which, and the web shows its phrase («ريحان يستخرج
 * المستندات»، «ريحان يلخص المستندات»…); no ``stage`` (older backends) = OCR.
 * ``done``: every step ended; ``notices`` are the user's lines («استخرجنا 100
 * صفحة من أصل 606 …»), also persisted on the reply as ``metadata.ocr_notices``.
 * Older backends never send it.
 */
export interface SSEOcrProgress {
  phase: "extracting" | "done";
  stage?: OcrStage;
  notices?: string[];
}

export interface SSEAgentRunFinished {
  agent_family: AgentFamily;
}

/** Emitted when an agent pauses to ask the user a question (ask_user tool). */
export interface SSEAgentQuestion {
  type: 'agent_question';
  run_id: string;
  question: string;
  suggestions?: string[];
  /**
   * Present only on a «بحث شامل» plan card's pause (the card itself rides the
   * saved row's `metadata.extended_plan`); absent on every other pause.
   */
  pause_reason?: 'extended_plan';
}

/** Emitted when a paused agent_run resumes after the user replied. */
export interface SSEAgentResumed {
  type: 'agent_resumed';
  run_id: string;
  agent_family: AgentFamily;
}

export interface SSEWorkspaceItemCreated {
  item_id: string;
  kind: WorkspaceItemKind;
  title: string;
  created_by: WorkspaceCreator;
  subtype?: string;
  /** Drafts as threads (./draft-threads) — a new draft, with the feature on. */
  draft_thread_id?: string;
  draft_no?: number;
  based_on_item_id?: string;
  change_label?: string;
}

export interface SSEWorkspaceItemUpdated {
  item_id: string;
  /** The user asked to see this draft again: open it. */
  open?: boolean;
}

export interface SSEWorkspaceItemLocked {
  item_id: string;
  locked_until: string;
}

export interface SSEWorkspaceItemUnlocked {
  item_id: string;
}

/**
 * Phase E (full_redesign §3.4a / §6.3 / §9 O5):
 *
 * Emitted by the orchestrator when the planner's responder concludes that a
 * prior workspace_item already covers the current question and therefore
 * sets ``build_artifact=False`` + ``referenced_item_id=<id>``. No new card
 * is published; the frontend surfaces a chip on the in-flight assistant
 * bubble that the user can click to jump to the existing card.
 */
export interface SSEReferencedExistingItem {
  type: "referenced_existing_item";
  item_id: string;
}

/**
 * next_step_suggestions plan §3.6: ``event: next_steps`` — 0–3 clickable
 * follow-ups for the answer just streamed (actions one-per-kind, plus up to
 * two ``answer`` chips — unified_responder plan §6.3). Emitted once, after the last
 * ``token`` and before ``done``, and only when non-empty. The same items are
 * persisted on the assistant row as ``metadata.next_steps``.
 */
export interface SSENextSteps {
  items: NextStep[];
}

/**
 * ``event: templates_used`` — the templates a writing turn's draft was built
 * on, emitted before the chat text tokens. Empty list = drafted without a
 * template. Persisted on the assistant row as ``metadata.templates_used``.
 */
export interface SSETemplatesUsed {
  items: TemplateUsed[];
}

// ==========================================
// SSE EVENTS — not consumed by the web (mobile Phase 2)
// ==========================================

/**
 * ``event: error`` — the run (or the send) failed. ``detail`` is Arabic and is
 * shown verbatim. ``code`` is optional: ``"QUOTA_UNAVAILABLE"`` (quota
 * refusal) or ``"PIPELINE_TIMEOUT"`` (message_service.py) — never branch on it
 * as an exhaustive set.
 */
export interface SSEError {
  detail: string;
  code?: string;
}

/** ``event: heartbeat`` — keep-alive every ~15 s, empty payload. Ignore it. */
export type SSEHeartbeat = Record<string, never>;

/**
 * ``event: agent_selected`` — the router picked a family (message_service
 * forwards ``{agent_family}``). The web ignores it.
 */
export interface SSEAgentSelected {
  agent_family: AgentFamily;
}

/**
 * Every event name ``message_service.stream_message`` writes to the wire, mapped
 * to its ``data:`` payload. Verified against the ``_sse_event(...)`` call sites
 * (2026-10-15). ``ask_user`` has a forwarding branch there but no producer in
 * ``agents/`` emits it, so it is deliberately not listed.
 */
export interface SSEEventMap {
  message_start: SSEMessageStart;
  token: SSEToken;
  duplicate: SSEDuplicate;
  quota_exceeded: SSEQuotaExceeded;
  parallel_limit: SSEParallelLimit;
  deep_search_gated: SSEDeepSearchGated;
  paid_feature_gated: SSEPaidFeatureGated;
  free_trial_started: SSEFreeTrialStarted;
  done: SSEDone;
  error: SSEError;
  heartbeat: SSEHeartbeat;
  status: SSEStatus;
  ocr_progress: SSEOcrProgress;
  agent_selected: SSEAgentSelected;
  agent_run_started: SSEAgentRunStarted;
  agent_progress: SSEAgentProgress;
  agent_run_finished: SSEAgentRunFinished;
  agent_question: SSEAgentQuestion;
  agent_resumed: SSEAgentResumed;
  workspace_item_created: SSEWorkspaceItemCreated;
  workspace_item_updated: SSEWorkspaceItemUpdated;
  workspace_item_locked: SSEWorkspaceItemLocked;
  workspace_item_unlocked: SSEWorkspaceItemUnlocked;
  referenced_existing_item: SSEReferencedExistingItem;
  next_steps: SSENextSteps;
  templates_used: SSETemplatesUsed;
  extra_usage: SSEExtraUsage;
  follow_up_questions: SSEFollowUpQuestions;
  follow_up_questions_pending: SSEFollowUpQuestionsPending;
  writer_progress: SSEWriterProgress;
}

export type SSEEventName = keyof SSEEventMap;

/** Runtime list of {@link SSEEventName} (30 names) — for name guards. */
export const SSE_EVENT_NAMES = [
  "message_start",
  "token",
  "duplicate",
  "quota_exceeded",
  "parallel_limit",
  "deep_search_gated",
  "paid_feature_gated",
  "free_trial_started",
  "done",
  "error",
  "heartbeat",
  "status",
  "ocr_progress",
  "agent_selected",
  "agent_run_started",
  "agent_progress",
  "agent_run_finished",
  "agent_question",
  "agent_resumed",
  "workspace_item_created",
  "workspace_item_updated",
  "workspace_item_locked",
  "workspace_item_unlocked",
  "referenced_existing_item",
  "next_steps",
  "templates_used",
  "extra_usage",
  "follow_up_questions",
  "follow_up_questions_pending",
  "writer_progress",
] as const satisfies readonly SSEEventName[];

/** Compile-time check: the runtime list covers every key of the map. */
type _MissingSSEName = Exclude<SSEEventName, (typeof SSE_EVENT_NAMES)[number]>;
const _allSSENamesListed: _MissingSSEName extends never ? true : never = true;
void _allSSENamesListed;

export function isSSEEventName(name: string): name is SSEEventName {
  return (SSE_EVENT_NAMES as readonly string[]).includes(name);
}
