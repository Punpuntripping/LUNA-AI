import {
  DEEP_STEPS,
  EXTENDED_STEPS,
  activeSearchStep,
  fillPercent,
  isMerging,
  searchStepStatus,
  type DeepSearchStage,
  type SSEAgentProgress,
  type SearchStep,
} from "@contracts";

import { formatCount, type ArabicPlural } from "@/lib/format";

import { NOTE_LEAVE_AR, type StageCell } from "./stage-card";

// Live deep_search tracker state — pure port of the web's chat-store
// `setDeepSearchProgress` / `appendDeepSearchLog` / `sealDeepSearchSummary`
// (frontend/stores/chat-store.ts). The engine feeds it; the card
// (components/chat/DeepSearchProgress.tsx) reads it through the pure card
// rules at the bottom of this file (the web's DeepSearchProgress config).

export interface DeepSearchProgressState {
  stage: DeepSearchStage;
  /** Latest Arabic detail line for the ACTIVE stage. */
  text: string | null;
  /** Monotonic — an event without counts never zeroes them. */
  sources: number;
  queries: number;
  /** «بحث في …» topic lines seen so far (live query counter). */
  topicsSeen: number;
  /** «بحث شامل» only (`data.searches`): the run's parallel searches — how
   *  many in all and how many have finished. `null` on an ordinary deep
   *  search; kept when a later event omits it. */
  searches: { total: number; done: number } | null;
  /** Client clock at the first progress event. */
  startedAt: number;
  /** Stage lines + `status` lines, capped. */
  log: string[];
}

/** Sealed totals of a finished run, keyed by assistant message id. Session only. */
export interface DeepSearchSummary {
  sources: number;
  elapsedMs: number;
  log: string[];
  /** «بحث شامل» run (`data.searches` seen) — the chip then says so (web
   *  chat-store `DeepSearchSummary.extended`). */
  extended: boolean;
}

const MAX_LOG = 200;

/** Prefix of a live sub-query status line (trailing space intended). */
export const DEEP_SEARCH_TOPIC_PREFIX = "بحث في ";

/** The two executors run in parallel, so stages can arrive out of order —
 *  the tracker never walks backwards. */
export const DEEP_SEARCH_STAGE_ORDER: Record<DeepSearchStage, number> = {
  planning: 0,
  searching: 1,
  evaluating: 2,
  aggregating: 3,
  writing: 4,
  done: 5,
};

/**
 * «بحث شامل» `data.searches` → progress state (web chat-store
 * `mergeSearches`): N parallel searches, M finished. `done` is monotonic and
 * never above `total`; an event without a valid block keeps the previous value.
 */
export function mergeSearches(
  prev: DeepSearchProgressState["searches"],
  raw: unknown,
): DeepSearchProgressState["searches"] {
  if (typeof raw !== "object" || raw === null) return prev;
  const { total, done } = raw as { total?: unknown; done?: unknown };
  if (
    typeof total !== "number" ||
    typeof done !== "number" ||
    !Number.isFinite(total) ||
    !Number.isFinite(done) ||
    total < 1
  ) {
    return prev;
  }
  const t = Math.round(total);
  return { total: t, done: Math.min(t, Math.max(prev?.done ?? 0, Math.round(done), 0)) };
}

export function applyProgress(
  prev: DeepSearchProgressState | null,
  event: SSEAgentProgress,
  nowMs: number,
): DeepSearchProgressState {
  // `stage`/`text` may be "" — an empty stage is treated as "unchanged".
  const stage: DeepSearchStage | null = event.stage && event.stage in DEEP_SEARCH_STAGE_ORDER ? event.stage : null;
  const detail = (event.text ?? "").trim() || null;
  const base: DeepSearchProgressState = prev ?? {
    stage: stage ?? "planning",
    text: null,
    sources: 0,
    queries: 0,
    topicsSeen: 0,
    searches: null,
    startedAt: nowMs,
    log: [],
  };
  const sources = typeof event.data?.sources === "number" ? Math.max(base.sources, event.data.sources) : base.sources;
  const queries = typeof event.data?.queries === "number" ? Math.max(base.queries, event.data.queries) : base.queries;
  const searches = mergeSearches(base.searches, event.data?.searches);
  const nextStage =
    stage && DEEP_SEARCH_STAGE_ORDER[stage] >= DEEP_SEARCH_STAGE_ORDER[base.stage] ? stage : base.stage;
  const stale = stage === null || nextStage !== stage;
  const text = stale ? base.text : (detail ?? (stage === base.stage ? base.text : null));
  const log = detail && base.log[base.log.length - 1] !== detail ? [...base.log, detail].slice(-MAX_LOG) : base.log;
  return { ...base, stage: nextStage, text, sources, queries, searches, log };
}

/** «بحث شامل» parallel searches in the tracker header (web DeepSearchProgress
 *  `SEARCH_FORMS`, same Arabic agreement). */
export const SEARCH_FORMS: ArabicPlural = {
  one: "بحث واحد",
  two: "بحثان متوازيان",
  few: "بحوث متوازية",
  many: "بحثًا متوازيًا",
};

/** «4 بحوث متوازية · اكتمل 1» — Latin digits (web `formatSearchesAr`). */
export function formatSearches(searches: { total: number; done: number }): string {
  return `${formatCount(searches.total, SEARCH_FORMS)} · اكتمل ${searches.done}`;
}

/** A `status` line. Returns `prev` unchanged when there is no live run (other
 *  families emit status lines too) or on an exact repeat. */
export function applyStatus(prev: DeepSearchProgressState | null, text: string): DeepSearchProgressState | null {
  const line = text.trim();
  if (!prev || !line || prev.log[prev.log.length - 1] === line) return prev;
  const log = [...prev.log, line].slice(-MAX_LOG);
  if (line.startsWith(DEEP_SEARCH_TOPIC_PREFIX)) {
    return { ...prev, text: line, topicsSeen: prev.topicsSeen + 1, log };
  }
  return { ...prev, log };
}

/** A run that never left "planning" searched nothing (the planner handed the
 * request back to the router, or the turn went to the prior-report check), so
 * its reply gets no chip. Same rule as the web store's `sealDeepSearchSummary`. */
export function isSealable(run: DeepSearchProgressState | null | undefined): run is DeepSearchProgressState {
  return !!run && run.stage !== "planning";
}

export function sealSummary(run: DeepSearchProgressState, nowMs: number): DeepSearchSummary {
  return {
    sources: run.sources,
    elapsedMs: Math.max(0, nowMs - run.startedAt),
    log: run.log,
    extended: run.searches !== null,
  };
}

// ─────────────────────────────────────────────────────────────────────────────
// The card — EDITABLE CONFIG copied from the web's DeepSearchProgress.tsx.
// Two runs share it:
//   • «بحث عميق» — one search (5 stages, 3 + 2);
//   • «بحث شامل» — parallel searches (`data.searches` on the events) and the
//     merger: 6 stages, 3 + 3, «دمج المصادر» before «عرض الإجابة».
// ─────────────────────────────────────────────────────────────────────────────

/** Card title — the first word of the header line. */
export const DEEP_TITLE = "بحث عميق";
export const EXTENDED_TITLE = "بحث شامل";

/** Header detail once the run has finished (before the card collapses). */
export const DONE_LINE = "اكتملت الإجابة";

/** Standing note ABOVE the card («شكرًا لتجربتك ريحان», StageNote): this run is
 *  long *by design*, and leaving is safe — the answer is here on return. */
export const DEEP_NOTE_BODY =
  "البحث العميق مصمَّم ليمرّ على كل المصادر ذات الصلة بسؤالك، وقد يستغرق من 3 إلى 5 دقائق. " +
  NOTE_LEAVE_AR;
export const EXTENDED_NOTE_BODY =
  "البحث الشامل يبحث في خيوط ملفك ببحوث متوازية ثم يدمجها في جواب واحد، وقد يستغرق من 5 إلى 10 دقائق. " +
  NOTE_LEAVE_AR;

interface StepCopy {
  /** Full name — shown whenever it fits; always the screen-reader name. */
  label: string;
  /** One-word fallback when three cells share a row and don't fit (phones). */
  short: string;
}

// Each step names what the pipeline is ACTUALLY doing at that point:
//   searching   = the executors' expanders + vector search
//   evaluating  = the per-sub-query rerankers. They live INSIDE the search
//                 loops, so this stage overlaps the tail of `searching` —
//                 hence the dashed seam between the two cells.
//   aggregating = the AGGREGATOR writing the answer (one search) — or, on
//                 «بحث شامل», every search's aggregator writing its report
//   merging     = «بحث شامل» only: the merger turning the reports into ONE
//                 answer (the backend stays at `aggregating`; every search done)
//   writing     = the responder turning that answer into the chat summary
const DEEP_COPY: Record<SearchStep, StepCopy> = {
  planning: { label: "تخطيط البحث", short: "التخطيط" },
  searching: { label: "البحث في الأنظمة والأحكام", short: "البحث" },
  evaluating: { label: "تقييم النتائج وترتيبها", short: "التقييم" },
  aggregating: { label: "كتابة الإجابة", short: "كتابة الإجابة" },
  merging: { label: "دمج المصادر", short: "الدمج" },
  writing: { label: "عرض الإجابة", short: "عرض الإجابة" },
};

const EXTENDED_COPY: Record<SearchStep, StepCopy> = {
  ...DEEP_COPY,
  aggregating: { label: "كتابة التقارير", short: "التقارير" },
  merging: { label: "دمج المصادر", short: "الدمج" },
  writing: { label: "عرض الإجابة", short: "العرض" },
};

/** Retrieved sources in the header ("24 مصدرًا") — same wording as the chip. */
export const SOURCE_FORMS: ArabicPlural = {
  one: "مصدر واحد",
  two: "مصدران",
  few: "مصادر",
  many: "مصدرًا",
};

/** Phones: «اكتمل 1 من 4» — the long form pushes the timer off the card. */
export function formatSearchesShort(searches: { total: number; done: number }): string {
  return `اكتمل ${searches.done} من ${searches.total}`;
}

/**
 * Cosmetic labels rotated in the header detail so the card never looks frozen.
 * The backend never relays sub-query lines (they expose the search logic —
 * owner, 2026-10-26), so these name a real running stage — never a query; they
 * do NOT fake counts or move a bar. `writing` has none: it shows the backend's
 * own label (`progress.text`).
 */
const DEEP_PHRASES: Partial<Record<SearchStep, readonly string[]>> = {
  planning: ["تحليل السؤال…", "تحديد نطاق البحث…", "اختيار المصادر…"],
  searching: ["صياغة استعلامات البحث…", "البحث في المصادر…", "جمع النتائج المرشّحة…"],
  evaluating: ["مطابقة النتائج بالأسئلة…", "استبعاد غير المتصل…", "ترجيح الأقوى…"],
  aggregating: ["ربط الأحكام بالمصادر…", "صياغة الإجابة…", "توثيق المراجع…"],
};

const EXTENDED_PHRASES: Partial<Record<SearchStep, readonly string[]>> = {
  planning: ["تجهيز البحوث المتوازية…"],
  searching: DEEP_PHRASES.searching,
  evaluating: DEEP_PHRASES.evaluating,
  aggregating: ["كتابة تقارير البحوث…", "ربط الأحكام بالمصادر…", "توثيق المراجع…"],
  merging: ["دمج التقارير في جواب واحد…", "التوفيق بين التقارير…", "توثيق المراجع…"],
};

/**
 * Each stage's creep time constant (≈ observed p50), not a promise.
 * «بحث عميق» — Logfire p50s over 109 turns (12–26 Oct 2026): planning ~19s,
 * aggregator 41–84s, responder ~57s; search ~30s.
 * «بحث شامل» — offline e2e 2026-11-24 + prod 11-27: searches with their reports
 * 4–6 min, the merger ~3 min (longer under load).
 */
const DEEP_EXPECTED_MS: Record<SearchStep, number> = {
  planning: 20_000,
  searching: 35_000,
  evaluating: 20_000,
  aggregating: 60_000,
  merging: 60_000,
  writing: 55_000,
};

const EXTENDED_EXPECTED_MS: Record<SearchStep, number> = {
  planning: 5_000,
  searching: 120_000,
  evaluating: 60_000,
  aggregating: 120_000,
  merging: 200_000,
  writing: 55_000,
};

/** The window widths where the web header changes (`sm:` / `min-[380px]:`). */
const SM_MIN_WIDTH = 640;
const SOURCES_MIN_WIDTH = 380;

/** Where a run stands, as the card reads it. */
export interface DeepSearchCardState {
  /** «بحث شامل» (`data.searches` seen). */
  extended: boolean;
  isDone: boolean;
  steps: readonly SearchStep[];
  /** «بحث شامل»: every search ended and the merger is writing the answer. */
  merging: boolean;
  /** The step running now; `null` once done. */
  activeKey: SearchStep | null;
}

export function deepSearchCardState(progress: DeepSearchProgressState): DeepSearchCardState {
  const isDone = progress.stage === "done";
  const extended = progress.searches !== null;
  const steps = extended ? EXTENDED_STEPS : DEEP_STEPS;
  const merging = isMerging(progress.stage, progress.searches, progress.text);
  const activeKey = isDone ? null : activeSearchStep(steps, progress.stage, merging);
  return { extended, isDone, steps, merging, activeKey };
}

/** The rotating phrases of the active step (none for `writing` / once done). */
export function deepSearchPhrases(card: DeepSearchCardState): readonly string[] | undefined {
  if (card.activeKey === null) return undefined;
  return (card.extended ? EXTENDED_PHRASES : DEEP_PHRASES)[card.activeKey];
}

/** Header detail: the active step's rotating phrase; `writing` (no phrases)
 *  shows the backend's own label; a finished run says so. */
export function deepSearchDetail(
  progress: DeepSearchProgressState,
  card: DeepSearchCardState,
  phraseIndex: number,
): string {
  if (card.isDone) return DONE_LINE;
  const phrases = deepSearchPhrases(card);
  return phrases ? phrases[phraseIndex % phrases.length] : (progress.text ?? "");
}

/** The ONLY announced text: the active stage's name (or the done line). */
export function deepSearchLiveLabel(card: DeepSearchCardState): string {
  if (card.isDone || card.activeKey === null) return DONE_LINE;
  return (card.extended ? EXTENDED_COPY : DEEP_COPY)[card.activeKey].label;
}

/** When each step was first seen — the origin of that step's creep. Kept per
 *  step (not just the current one) because `searching` keeps creeping while
 *  `evaluating` runs beside it. Same object back when nothing is new. */
export function markStepStart(
  starts: Partial<Record<SearchStep, number>>,
  activeKey: SearchStep | null,
  nowMs: number,
): Partial<Record<SearchStep, number>> {
  if (activeKey === null || starts[activeKey] !== undefined) return starts;
  return { ...starts, [activeKey]: nowMs };
}

/** The card's cells — every one its own bar (`fillPercent`), a step done only
 *  when the pipeline really moved past it. Deep: 3 + 2; «بحث شامل»: 3 + 3. */
export function deepSearchCells(
  progress: DeepSearchProgressState,
  card: DeepSearchCardState,
  stepStarts: Partial<Record<SearchStep, number>>,
  nowMs: number,
): StageCell[] {
  const copy = card.extended ? EXTENDED_COPY : DEEP_COPY;
  const expected = card.extended ? EXTENDED_EXPECTED_MS : DEEP_EXPECTED_MS;
  return card.steps.map((step, i) => {
    const status = searchStepStatus(step, card.steps, progress.stage, card.merging);
    const begin = stepStarts[step] ?? (step === "searching" ? stepStarts.evaluating : undefined) ?? nowMs;
    const span: 2 | 3 = card.extended || i < 3 ? 2 : 3;
    return {
      key: step,
      label: copy[step].label,
      short: copy[step].short,
      span,
      seamBefore: step === "evaluating",
      status,
      fill: fillPercent(status, Math.max(0, nowMs - begin), expected[step]),
    };
  });
}

/** The counts before the timer, as the web's phone header shows them:
 *  «بحث شامل» → «اكتمل 1 من 4» (the long form from 640 px up) and no sources
 *  below 640 px (the searches count wins the room); «بحث عميق» → sources from
 *  380 px up. `null` = not shown. */
export function deepSearchExtras(
  progress: DeepSearchProgressState,
  windowWidth: number,
): { searches: string | null; sources: string | null } {
  const wide = windowWidth >= SM_MIN_WIDTH;
  const searches = progress.searches
    ? wide
      ? formatSearches(progress.searches)
      : formatSearchesShort(progress.searches)
    : null;
  const roomForSources = progress.searches ? wide : windowWidth >= SOURCES_MIN_WIDTH;
  const sources = progress.sources > 0 && roomForSources ? formatCount(progress.sources, SOURCE_FORMS) : null;
  return { searches, sources };
}
