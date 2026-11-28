import { useQuery } from "@tanstack/react-query";
import { useMemo } from "react";
import { useStore } from "zustand";

import { getUsage, type UsageReport } from "@/api/usage";
import { usageKeys } from "@/chat/use-parallel-cap";

import { budgetFromUsage, planFiles, type OcrFilePreview } from "./ocr-budget";
import type { PendingAttachment } from "./upload-manager";
import { attachmentUploads } from "./uploader";

export { attachmentGate, type AttachmentGate } from "./upload-manager";

const EMPTY: PendingAttachment[] = [];

/** The composer chips of one conversation (`null` = c/new: none yet). */
export function useConversationAttachments(conversationId: string | null): PendingAttachment[] {
  return useStore(attachmentUploads.store, (s) => (conversationId ? s.byConversation[conversationId] ?? EMPTY : EMPTY));
}

/**
 * #20 — the OCR page-budget preview per chip (web FilePreview): how many of
 * each attached PDF's pages OCR will read, planned over all the chips
 * together. `/usage` is fetched only once a PDF with a counted page length is
 * attached. Null = nothing to preview (no budget, unlimited plan shows none).
 */
export function useOcrPreviews(chips: readonly PendingAttachment[]): ReadonlyMap<string, OcrFilePreview> | null {
  const hasCountedPdf = chips.some((c) => (c.pageCount ?? 0) > 0);
  const { data: usage } = useQuery<UsageReport>({
    queryKey: usageKeys.current(),
    queryFn: getUsage,
    enabled: hasCountedPdf,
    staleTime: 60_000,
    refetchOnWindowFocus: false,
  });
  return useMemo(() => {
    const budget = budgetFromUsage(usage);
    return budget ? planFiles(chips, budget) : null;
  }, [chips, usage]);
}
