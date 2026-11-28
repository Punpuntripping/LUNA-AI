import { memo } from "react";

import { useIsExtracting, useRunningAgent } from "@/chat/stream-store";

import { DeepSearchProgress } from "./DeepSearchProgress";
import { FilesProgress } from "./FilesProgress";
import { TypingIndicator } from "./TypingIndicator";

// The row shown while an answer is on its way (port of the web's ThinkingRow,
// MessageList.tsx). The steps on this turn's files (`ocr_progress`) run before
// the router picks a family, so their card («تجهيز المستندات») wins while on.
// A deep_search runs for minutes, so it gets the stage card («بحث عميق» /
// «بحث شامل») — live, or frozen at its last stage after the stream detached
// (resume / network drop; stream-store keeps it); every other family the
// rotating phrase. Only these two flips are read here — the progress itself is
// read by the cards, so a progress event never re-renders this row.

export const Thinking = memo(function Thinking({ conversationId }: { conversationId: string }) {
  const isExtracting = useIsExtracting(conversationId);
  const family = useRunningAgent(conversationId);
  if (isExtracting) return <FilesProgress conversationId={conversationId} />;
  if (family === "deep_search") return <DeepSearchProgress conversationId={conversationId} />;
  // key: a new family restarts the phrase rotation from its first phrase.
  return <TypingIndicator key={family ?? "default"} family={family} />;
});

export { TypingIndicator };
