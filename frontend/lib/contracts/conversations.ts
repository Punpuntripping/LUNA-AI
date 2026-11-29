// Conversation list/detail shapes — moved verbatim from frontend/types/index.ts
// (the web re-exports them from `@/types`).

// ==========================================
// CONVERSATIONS
// ==========================================

/**
 * Which shared demo conversation a row is (`demo_key` on the payload):
 * `"workspace"` = the original «محادثة تجريبية» (the مخرج / references tour),
 * `"shamil"` = «محادثة تجريبية — البحث الشامل» (shamil_demo_tour.md).
 *
 * The fixture ids live in `backend/app/services/demo_service.py` ONLY; clients
 * branch on this key, never on an id.
 */
export type DemoKey = "workspace" | "shamil";

/** Every key, in the sidebar's order (the backend sends them in this order). */
export const DEMO_KEYS: readonly DemoKey[] = ["shamil", "workspace"] as const;

export function isDemoKey(value: unknown): value is DemoKey {
  return typeof value === "string" && (DEMO_KEYS as readonly string[]).includes(value);
}

/**
 * The demo key of a row, or null when it is not a demo.
 *
 * `is_demo` stays the switch: a row without it is never a demo, whatever
 * `demo_key` says. A demo row with no (or an unknown) `demo_key` is a backend
 * older than the key — only the original demo existed then — so it reads as
 * `"workspace"`.
 */
export function conversationDemoKey(
  conversation: Pick<ConversationSummary, "is_demo" | "demo_key"> | null | undefined,
): DemoKey | null {
  if (conversation?.is_demo !== true) return null;
  return isDemoKey(conversation.demo_key) ? conversation.demo_key : "workspace";
}

export interface ConversationSummary {
  conversation_id: string;
  case_id?: string | null;
  title_ar?: string | null;
  message_count: number;
  is_active: boolean;
  created_at: string;
  updated_at: string;
  /** True when the conversation is starred (pinned to the top of lists). */
  is_starred: boolean;
  /** ISO timestamp the conversation was starred, or null when not starred. */
  starred_at?: string | null;
  /**
   * Trimmed excerpt of the matching message content — set ONLY on search
   * results where the match was in a message body (``match_type === 'message'``).
   * Null for title matches and for non-search listings.
   */
  snippet?: string | null;
  /**
   * Where the search term matched: ``'title'`` (in title_ar), ``'message'``
   * (in a message body, with ``snippet`` populated), or null for non-search
   * listings.
   */
  match_type?: 'title' | 'message' | null;
  /**
   * DERIVED, server-side: this row is the ONE shared «محادثة تجريبية» every
   * account sees (demo_conversation_product_tour §3.2). The id itself never
   * reaches the client — components branch on this flag alone, so the fixture
   * can be repointed backend-side without a frontend release.
   *
   * Read-only for everyone (D2): the composer becomes a hint bar, the WI's
   * 👍/👎 are hidden (`workspace_items.feedback` is ONE shared column),
   * مشاركة / حفظ كمدونة / «+» render disabled, and «حذف» becomes «إخفاء» —
   * a per-user preference flag, never a shared soft-delete (D8).
   *
   * Absent on every ordinary conversation, hence optional.
   */
  is_demo?: boolean;
  /**
   * DERIVED, server-side, beside `is_demo`: WHICH demo this row is (there are
   * two since shamil_demo_tour.md). Null / absent on every ordinary
   * conversation and on payloads from a backend older than the field — read
   * it through `conversationDemoKey`, which maps that case to `"workspace"`.
   */
  demo_key?: DemoKey | null;
}

export interface ConversationDetail extends ConversationSummary {
  model_name?: string | null;
}

export interface ConversationListResponse {
  conversations: ConversationSummary[];
  total: number;
  has_more: boolean;
}

export interface CreateConversationRequest {
  case_id?: string | null;
}
