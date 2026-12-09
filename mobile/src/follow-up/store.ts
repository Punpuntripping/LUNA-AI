import { createStore, type StoreApi } from "zustand/vanilla";

import type { FollowUpQuestion } from "@contracts";

import { SHEET_MAX_QUESTIONS } from "./model";

// Which «أسئلة المتابعة» sheet is up, per conversation. Server truth (the
// questions themselves) stays in TanStack Query; this holds only the sheet the
// chat screen is showing. Pure (no React) — the hooks live in use-follow-ups.
//
// «Never on opening a conversation»: a LIVE opening (the SSE event, the late
// poll) only takes while that conversation's chat is on screen, and the screen
// closes its sheet when it leaves the conversation — so nothing is ever
// waiting to pop up on a later visit.

/** `live` = slid up on its own; `line` / `pill` = the user reopened it. */
export type FollowUpSheetOrigin = "live" | "line" | "pill";

export interface FollowUpSheetState {
  /** A new number per opening (the sheet remounts: a fresh run of answers). */
  seq: number;
  origin: FollowUpSheetOrigin;
  /** A snapshot: a refetch never swaps the questions under the reader. */
  questions: FollowUpQuestion[];
}

export interface FollowUpStoreState {
  sheets: Record<string, FollowUpSheetState>;
}

export interface FollowUpStore {
  api: StoreApi<FollowUpStoreState>;
  /** The chat on screen (set while its screen is focused). */
  setVisible(conversationId: string): void;
  clearVisible(conversationId: string): void;
  /** False when nothing opened (no questions, or a live one off screen). */
  open(conversationId: string, questions: readonly FollowUpQuestion[], origin: FollowUpSheetOrigin): boolean;
  close(conversationId: string): void;
  /** Sign-out: nothing of one account survives into the next. */
  reset(): void;
}

export function createFollowUpStore(): FollowUpStore {
  const api = createStore<FollowUpStoreState>()(() => ({ sheets: {} }));
  let visible: string | null = null;
  let seq = 0;

  return {
    api,
    setVisible: (conversationId) => {
      visible = conversationId;
    },
    clearVisible: (conversationId) => {
      if (visible === conversationId) visible = null;
    },
    open: (conversationId, questions, origin) => {
      if (questions.length === 0) return false;
      if (origin === "live" && visible !== conversationId) return false;
      seq += 1;
      const sheet: FollowUpSheetState = { seq, origin, questions: questions.slice(0, SHEET_MAX_QUESTIONS) };
      api.setState((s) => ({ sheets: { ...s.sheets, [conversationId]: sheet } }));
      return true;
    },
    close: (conversationId) => {
      api.setState((s) => {
        if (!(conversationId in s.sheets)) return s;
        const sheets = { ...s.sheets };
        delete sheets[conversationId];
        return { sheets };
      });
    },
    reset: () => {
      visible = null;
      api.setState({ sheets: {} });
    },
  };
}
