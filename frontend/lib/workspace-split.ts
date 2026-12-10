// The chat | pane split when an agent's output opens.

/**
 * The chat's share (%) when a deep search or «بحث شامل» output opens: pane 60,
 * chat 40 — the chat keeps room for the reply and its «أسئلة المتابعة» sheet
 * (owner 2026-12-10; was 25).
 */
export const CHAT_SHARE_FOR_SEARCH = 40;

/** The chat's share (%) when the writer's output opens (owner 2026-11-27). */
export const CHAT_SHARE_FOR_WRITER = 25;

/**
 * The chat's share for a new item that opens on its own, or null to keep the
 * user's split:
 * - «تحليل قانوني» (`agent_search` · `legal_synthesis` — a deep search report,
 *   and each «بحث شامل» report) and the «بحث شامل» merged answer
 *   (`agent_search` · `extended_synthesis`) → CHAT_SHARE_FOR_SEARCH;
 * - the writer's output (`agent_writing`) → CHAT_SHARE_FOR_WRITER;
 * - everything else (notes, attachments, «الإحالات»…) → null.
 */
export function chatShareForOpenedItem(
  kind: string | null | undefined,
  subtype: string | null | undefined,
): number | null {
  if (kind === "agent_writing") return CHAT_SHARE_FOR_WRITER;
  if (kind === "agent_search" && (subtype === "legal_synthesis" || subtype === "extended_synthesis")) {
    return CHAT_SHARE_FOR_SEARCH;
  }
  return null;
}
