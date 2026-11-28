/**
 * «إخفاء» for the shared demo conversations — the pure half (no React, no
 * store), so it can be unit-tested and read by every list that filters demos.
 *
 * There are TWO demos since shamil_demo_tour.md («محادثة تجريبية» = key
 * `"workspace"`, «محادثة تجريبية — البحث الشامل» = key `"shamil"`), and each is
 * hidden on its own. The choice is kept per DEMO KEY, not per conversation id:
 * the client never holds the fixture ids (they live in
 * `backend/app/services/demo_service.py` only), and a key survives the backend
 * repointing a demo to a new fixture row.
 *
 * Stored as two FLAT preference keys (`merge_preferences` is a shallow merge):
 * - `hidden_demo_keys: DemoKey[]` — the list, the one this code writes.
 * - `demo_conversation_hidden: true` — the pre-list boolean. It meant "the
 *   demo" when only the original existed, so it reads as `"workspace"` hidden
 *   (nobody's earlier choice is lost, and the new demo still shows). Hiding the
 *   original demo keeps writing it too, so an older tab / a rolled-back build
 *   still honours the choice.
 */

import {
  conversationDemoKey,
  isDemoKey,
  type ConversationSummary,
  type DemoKey,
} from "./contracts/conversations";

/** The preference keys this module reads/writes. */
export const HIDDEN_DEMO_KEYS_PREF = "hidden_demo_keys";
export const LEGACY_DEMO_HIDDEN_PREF = "demo_conversation_hidden";

/** Hidden demo keys from a hydrated preferences blob (legacy boolean folded in). */
export function hiddenDemoKeysFromPreferences(
  prefs: Readonly<Record<string, unknown>> | null | undefined,
): DemoKey[] {
  const out: DemoKey[] = [];
  const raw = prefs?.[HIDDEN_DEMO_KEYS_PREF];
  if (Array.isArray(raw)) {
    for (const value of raw) {
      if (isDemoKey(value) && !out.includes(value)) out.push(value);
    }
  }
  if (prefs?.[LEGACY_DEMO_HIDDEN_PREF] === true && !out.includes("workspace")) {
    out.push("workspace");
  }
  return out;
}

/** `keys` plus `key` (same array back when it is already there). */
export function withHiddenDemoKey(keys: readonly DemoKey[], key: DemoKey): readonly DemoKey[] {
  return keys.includes(key) ? keys : [...keys, key];
}

/** The PATCH body that records `next` (the full list after a hide). */
export function hiddenDemoKeysPatch(next: readonly DemoKey[]): Record<string, unknown> {
  const patch: Record<string, unknown> = { [HIDDEN_DEMO_KEYS_PREF]: [...next] };
  if (next.includes("workspace")) patch[LEGACY_DEMO_HIDDEN_PREF] = true;
  return patch;
}

/** Is this row a demo the user has hidden? Ordinary rows: never. */
export function isHiddenDemo(
  conversation: Pick<ConversationSummary, "is_demo" | "demo_key"> | null | undefined,
  hiddenKeys: readonly DemoKey[],
): boolean {
  const key = conversationDemoKey(conversation);
  return key !== null && hiddenKeys.includes(key);
}
