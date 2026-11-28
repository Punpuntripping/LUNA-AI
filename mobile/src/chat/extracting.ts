import { FILE_STEPS, type OcrStage } from "@contracts";

// «تجهيز المستندات» — live state of the steps on this turn's files before the
// answer (`ocr_progress`: OCR → summary → the segmenter → the citation pins →
// «الخيوط»). Pure port of the web's chat-store `setExtractingDocuments`
// (frontend/stores/chat-store.ts). The engine feeds it (stream-store
// `ocrProgress`); FilesProgress and the typing indicator read it
// (`useExtracting` / `useIsExtracting`). `null` = no step is running.

export interface ExtractingState {
  /** The step running now — MONOTONIC (`FILE_STEPS` order): an out-of-order
   *  event never walks the card back. */
  stage: OcrStage;
  /** Client clock at this turn's first `ocr_progress` (the card's timer). */
  startedAt: number;
  /** When each step was first seen — the origin of that step's bar creep
   *  (`fillPercent(status, now - stageStarts[step], expectedMs)`). A skipped
   *  step has no entry: it shows full once a later step starts. */
  stageStarts: Partial<Record<OcrStage, number>>;
}

function knownStage(value: unknown): OcrStage | null {
  return typeof value === "string" && (FILE_STEPS as readonly string[]).includes(value) ? (value as OcrStage) : null;
}

/**
 * One `ocr_progress` event → the next state.
 *
 * - `phase: "extracting"` — a step started. No `stage` (an older backend) = OCR,
 *   like the web. A stage this build does not know (a newer backend) keeps the
 *   current step instead of showing an unknown key.
 * - anything else (`phase: "done"`) — every step ended → `null`.
 *
 * Returns `prev` itself when nothing changed (a repeated event), so a selector
 * on it does not re-render.
 */
export function applyOcrProgress(
  prev: ExtractingState | null,
  event: { phase?: unknown; stage?: unknown },
  nowMs: number,
): ExtractingState | null {
  if (event.phase !== "extracting") return null;
  const absent = event.stage === undefined || event.stage === null || event.stage === "";
  const incoming: OcrStage = knownStage(event.stage) ?? (absent ? "extracting" : (prev?.stage ?? "extracting"));
  const next =
    prev !== null && FILE_STEPS.indexOf(incoming) < FILE_STEPS.indexOf(prev.stage) ? prev.stage : incoming;
  if (prev !== null && prev.stage === next && prev.stageStarts[next] !== undefined) return prev;
  return {
    stage: next,
    startedAt: prev?.startedAt ?? nowMs,
    stageStarts:
      prev?.stageStarts[next] !== undefined ? prev.stageStarts : { ...(prev?.stageStarts ?? {}), [next]: nowMs },
  };
}
