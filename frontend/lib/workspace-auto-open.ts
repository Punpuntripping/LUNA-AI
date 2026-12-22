// Which new cards open the pane on their own during a run (desktop only — the
// caller checks the viewport). .claude/plans/sources_button_outputs.md §3.
// Pure TS, unit-tested; hooks/use-chat.ts holds one `RunAutoOpen` per send.

import { EXTENDED_SYNTHESIS_SUBTYPE } from "./contracts/extended-synthesis";

/** A card a run just created (the `workspace_item_created` event). */
export interface CreatedCard {
  item_id: string;
  kind: string;
  subtype?: string | null;
  /** Set on a draft of a thread (lib/contracts/draft-threads). */
  draft_thread_id?: string | null;
  draft_no?: number | null;
}

/** What a run remembers between its cards and its `done`. */
export interface RunAutoOpen {
  /** The first report of a «بحث شامل» run — filed, not opened. */
  firstShamilReport: CreatedCard | null;
  /** The run created its merged answer (`extended_synthesis`). */
  mergedAnswer: boolean;
}

export const RUN_AUTO_OPEN_START: RunAutoOpen = { firstShamilReport: null, mergedAnswer: false };

/**
 * A card arrives. Opens:
 * - «النصوص المثبّتة»: never — supporting material, written while the search
 *   still runs; it would take the pane the report is about to open in.
 * - the «بحث شامل» merged answer: always (as before — full page, chat share).
 * - a «بحث شامل» report (`inShamilRun`, anything but the merged answer): never.
 *   Reports are filed into «المخرجات» as they land; the first is remembered for
 *   `done` (owner Q3).
 * - everything else (an ordinary deep search, the writer…): yes, as before.
 */
export function onCardCreated(
  state: RunAutoOpen,
  card: CreatedCard,
  inShamilRun: boolean,
): { open: boolean; state: RunAutoOpen } {
  if (card.kind === "pinned_texts") return { open: false, state };
  if (card.subtype === EXTENDED_SYNTHESIS_SUBTYPE) {
    return { open: true, state: { ...state, mergedAnswer: true } };
  }
  if (inShamilRun) {
    return {
      open: false,
      state: state.firstShamilReport ? state : { ...state, firstShamilReport: card },
    };
  }
  return { open: true, state };
}

/**
 * At `done`: a «بحث شامل» run that filed reports but no merged answer opens its
 * FIRST report now (owner Q3); any other run opens nothing more.
 */
export function cardToOpenAtDone(state: RunAutoOpen): CreatedCard | null {
  return state.mergedAnswer ? null : state.firstShamilReport;
}
