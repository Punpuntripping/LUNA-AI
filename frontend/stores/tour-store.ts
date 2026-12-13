import { create } from "zustand";
import type { TourScriptKey } from "@/components/tour/tour-content";

/**
 * Open/step state for the coach-mark tours that run on the real UI of the
 * shared demo conversations (plan §5.1) — «جولة المخرجات» on the original demo
 * and the «البحث الشامل» tour on the second one (shamil_demo_tour.md).
 *
 * Lives in a store rather than component state for the same reason
 * `onboarding-store.ts` does: entry points outside the overlay's subtree have
 * to be able to (re)open it, and the first-run trigger fires from a component
 * that is not the overlay.
 *
 * Deliberately dumb: no persistence, no step table, no knowledge of a script's
 * length. `TourOverlay` owns the scripts (`components/tour/tour-content.ts`),
 * picks one by `scriptKey`, and closes the tour when `stepIndex` walks past its
 * end, so adding a step is a one-file change.
 */

/**
 * Engine → pane: "show «الملفات» → «الخيوط» in this conversation" (the
 * «البحث الشامل» tour's step 2). The pane tab and the «الخيوط» | «الملفات»
 * switch are LOCAL state of `WorkspacePane` / `PaneFilesTab` (and Radix Tabs
 * switch on mousedown, so a synthetic `.click()` cannot drive them) — they
 * read this instead. `seq` makes a repeat request a new value. It stands while
 * its step is active (a «الملفات» tab mounted mid-step opens on «الخيوط») and
 * is cleared when the step ends or the tour closes.
 */
export interface TourPaneRequest {
  conversationId: string;
  view: "threads";
  seq: number;
  /**
   * A one-off request from outside the tour — the «الخيوط» row of the «افتح
   * المصادر» menu under an answer (sources_button_outputs.md §1). The «الملفات»
   * tab clears it once it has switched to «الخيوط», so the next visit to the
   * tab opens on «الملفات» as usual. A tour request has no `once`: it stands
   * for its step.
   */
  once?: boolean;
}

interface TourState {
  isOpen: boolean;
  /** Which script is running (the demo it was opened for). */
  scriptKey: TourScriptKey;
  /** 0-based index into the running script. */
  stepIndex: number;
  paneRequest: TourPaneRequest | null;
  /**
   * Open at step 0. Reopening ALWAYS restarts — never resumes mid-tour (§8).
   * No key ⇒ the original «جولة المخرجات» script.
   */
  open: (scriptKey?: TourScriptKey) => void;
  close: () => void;
  /**
   * Advance one step.
   *
   * `from` is a concurrency guard, not decoration: the stall-guard «التالي»
   * clicks the real anchor and then advances, while the store/DOM watcher may
   * observe that same transition in the same tick and try to advance too.
   * Passing the index the caller believes is current makes the second call a
   * no-op instead of a double skip.
   */
  next: (from?: number) => void;
  prev: () => void;
  goTo: (index: number) => void;
  requestPaneThreads: (conversationId: string, options?: { once?: boolean }) => void;
  clearPaneRequest: () => void;
}

let paneRequestSeq = 0;

export const useTourStore = create<TourState>((set) => ({
  isOpen: false,
  scriptKey: "workspace",
  stepIndex: 0,
  paneRequest: null,

  open: (scriptKey = "workspace") =>
    set({ isOpen: true, scriptKey, stepIndex: 0, paneRequest: null }),

  close: () => set({ isOpen: false, paneRequest: null }),

  next: (from) =>
    set((state) => {
      if (from !== undefined && state.stepIndex !== from) return state;
      return { stepIndex: state.stepIndex + 1 };
    }),

  prev: () =>
    set((state) => ({ stepIndex: Math.max(0, state.stepIndex - 1) })),

  goTo: (index) => set({ stepIndex: Math.max(0, index) }),

  requestPaneThreads: (conversationId, options) => {
    paneRequestSeq += 1;
    set({
      paneRequest: {
        conversationId,
        view: "threads",
        seq: paneRequestSeq,
        ...(options?.once ? { once: true } : {}),
      },
    });
  },

  clearPaneRequest: () =>
    set((state) => (state.paneRequest === null ? state : { paneRequest: null })),
}));
