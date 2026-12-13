import { createContext, useContext } from "react";

import type { FollowUpQuestion, PlanChoicePayload } from "@contracts";

import type { ArtifactInfoMap, ArtifactKinds } from "@/chat/use-workspace-lookup";

// Callbacks + per-conversation facts every row needs. Provided once by the
// chat screen with a STABLE value (callbacks read refs), so FlashList rows do
// not re-render when the screen does.

export interface ChatRowActions {
  conversationId: string;
  isDemo: boolean;
  artifactKinds: ArtifactKinds;
  /** `null` while the conversation's cards are still loading. */
  artifactInfo: ArtifactInfoMap | null;
  /** Paste a next-step prompt into the composer (never sends). */
  pasteIntoComposer: (text: string) => void;
  /** «تعديل» → «حفظ وإرسال»: a NEW send with the edited text. */
  editAndResend: (text: string) => void;
  /** This user message's inline editor opened (`true`) / closed (`false`) —
   *  the screen keeps that row in view above the keyboard (QA F3). Closing
   *  only clears the screen's state if it still points at this message. */
  setEditingMessage: (messageId: string, editing: boolean) => void;
  /** The inline editor's input focus (and press) / blur — the list follows the
   *  keyboard only while the composer or this editor owns it
   *  (chat/keyboard-freeze.ts). */
  onInputFocus: () => void;
  onInputBlur: () => void;
  retry: (userMessageId: string) => void;
  regenerate: (assistantMessageId: string) => void;
  openCitation: (artifactId: string, n: number) => void;
  /** «افتح ال…» — reopen an agent output over the chat (the ArtifactSheet). */
  openArtifact: (itemId: string) => void;
  /** «بحث شامل» plan-card button: SENDS `label` as a normal message carrying
   *  the choice (web ChatContainer `handlePlanChoice`). Resolves when that send
   *  ends, so the card can release its local lock. Never rejects. */
  choosePlan: (choice: PlanChoicePayload, label: string) => Promise<void>;
  /** «أسئلة المتابعة»: the conversation's open + pending questions (a reply
   *  with any of its own shows the line under it). Empty on the demo. */
  followUpQuestions: FollowUpQuestion[];
  /** The line under a reply: reopen that reply's questions in the sheet. */
  openFollowUps: (assistantMessageId: string) => void;
}

const ChatRowContext = createContext<ChatRowActions | null>(null);

export const ChatRowProvider = ChatRowContext.Provider;

export function useChatRow(): ChatRowActions {
  const ctx = useContext(ChatRowContext);
  if (!ctx) throw new Error("useChatRow outside ChatRowProvider");
  return ctx;
}
