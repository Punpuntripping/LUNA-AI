import { FILE_STEPS, fileStepStatus, fillPercent, type OcrStage } from "@contracts";

import type { ExtractingState } from "./extracting";
import { NOTE_LEAVE_AR, type StageCell } from "./stage-card";

// ─────────────────────────────────────────────────────────────────────────────
// «تجهيز المستندات» — EDITABLE CONFIG copied from the web's FilesProgress.tsx.
//
// The steps on this turn's files before the answer (`ocr_progress`,
// extended_search.md D34) — OCR → summary → the segmenter → the citation pins
// → the angle map. Same card as the deep search one: each step is its own bar,
// a step is ✓ only when a later one really starts.
// ─────────────────────────────────────────────────────────────────────────────

export const FILES_TITLE = "تجهيز المستندات";

/**
 * «شكرًا لتجربتك ريحان» note above the card (StageNote), same role as the
 * deep search one: this wait is long by design, and leaving is safe. The time
 * range follows prod (2026-11-20…27): segmenter start → stored angle map
 * 2.8 min median, 5.9 min p90; a short file without a map takes under a minute.
 */
export const FILES_NOTE_BODY =
  "ريحان يقرأ مستنداتك قبل أن يجيب: يستخرج نصّها ويلخّصها ويرتّب أقسامها ويستخرج خيوطها، " +
  "وقد يستغرق ذلك من دقيقة إلى 5 دقائق بحسب حجم المستندات. " +
  NOTE_LEAVE_AR;

/** The header line while a step runs — owner wording 2026-11-27. */
const STEP_LINE: Record<OcrStage, string> = {
  extracting: "ريحان يستخرج المستندات",
  summarizing: "ريحان يلخص المستندات",
  arranging: "ريحان يرتب المستندات",
  organizing: "ريحان ينظم المستندات",
  threads: "ريحان يستخرج الخيوط",
};

/** Cell names (full / one word when three share a row on a phone). */
const STEP_COPY: Record<OcrStage, { label: string; short: string; span: 2 | 3 }> = {
  extracting: { label: "استخراج المستندات", short: "الاستخراج", span: 2 },
  summarizing: { label: "تلخيص المستندات", short: "التلخيص", span: 2 },
  arranging: { label: "ترتيب المستندات", short: "الترتيب", span: 2 },
  organizing: { label: "تنظيم المستندات", short: "التنظيم", span: 3 },
  threads: { label: "استخراج الخيوط", short: "الخيوط", span: 3 },
};

/**
 * Each step's creep time constant (≈ prod p50, not a promise). Prod 11-20…27:
 * segmenter 37 s median; segmenter start → stored angle map 2.8 min median.
 * OCR depends on the page count; the summary and the pins take seconds.
 */
const EXPECTED_MS: Record<OcrStage, number> = {
  extracting: 20_000,
  summarizing: 15_000,
  arranging: 45_000,
  organizing: 10_000,
  threads: 150_000,
};

// ─────────────────────────────────────────────────────────────────────────────

/** What the card shows for the extracting slice (`null` → the first step, the
 *  timer at 00:00 — the web's `stage ?? "extracting"`). */
export function filesCard(
  state: ExtractingState | null,
  nowMs: number,
): { detail: string; liveLabel: string; elapsedMs: number; cells: StageCell[] } {
  const current: OcrStage = state?.stage ?? "extracting";
  const cells: StageCell[] = FILE_STEPS.map((step) => {
    const status = fileStepStatus(step, current);
    const begin = state?.stageStarts[step] ?? nowMs;
    return {
      key: step,
      ...STEP_COPY[step],
      status,
      fill: fillPercent(status, Math.max(0, nowMs - begin), EXPECTED_MS[step]),
    };
  });
  return {
    detail: STEP_LINE[current],
    liveLabel: STEP_COPY[current].label,
    elapsedMs: state ? Math.max(0, nowMs - state.startedAt) : 0,
    cells,
  };
}
