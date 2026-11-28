/**
 * The items the «البحث الشامل» tour navigates to, DERIVED from the demo
 * conversation's workspace list — never a hardcoded id (the fixture ids live
 * in the backend's `demo_service.py` only, so repointing the demo is a backend
 * change).
 *
 * Pure (no React, no store) so the rule is unit-tested; `TourOverlay` feeds
 * it the `useConversationWorkspace` list the chat already holds.
 */

import { isExtendedSynthesis } from "../../lib/contracts/extended-synthesis";
import type { WorkspaceItem } from "../../lib/contracts/agents";

type TargetRow = Pick<WorkspaceItem, "item_id" | "kind" | "metadata">;

/** The conversation's attachment (kind `attachment`) — the file step 1 opens. */
export function tourAttachmentItemId(items: readonly TargetRow[] | null | undefined): string | null {
  return items?.find((item) => item.kind === "attachment")?.item_id ?? null;
}

/**
 * The merged «بحث شامل» answer (subtype `extended_synthesis`) — the item steps
 * 4 and 5 open. Only an `agent_search` row can be one (the merger writes it as
 * one), which keeps a stray subtype on another kind from matching.
 */
export function tourMergedItemId(items: readonly TargetRow[] | null | undefined): string | null {
  return (
    items?.find((item) => item.kind === "agent_search" && isExtendedSynthesis(item.metadata))
      ?.item_id ?? null
  );
}
