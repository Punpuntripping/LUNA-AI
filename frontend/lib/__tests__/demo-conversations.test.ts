import assert from "node:assert/strict";
import { test } from "node:test";

import {
  hiddenDemoKeysFromPreferences,
  hiddenDemoKeysPatch,
  isHiddenDemo,
  withHiddenDemoKey,
} from "../demo-conversations";
import { conversationDemoKey, isDemoKey } from "../contracts/conversations";

/**
 * «إخفاء» per demo (shamil_demo_tour.md, Web §8): a list of hidden demo keys,
 * with the old single boolean read as "the original demo hidden".
 *
 * Run:  cd frontend && npx tsx --test lib/__tests__/demo-conversations.test.ts
 */

test("demo_key: is_demo is the switch; a keyless demo is the original", () => {
  assert.equal(conversationDemoKey({ is_demo: true, demo_key: "shamil" }), "shamil");
  assert.equal(conversationDemoKey({ is_demo: true, demo_key: "workspace" }), "workspace");
  assert.equal(conversationDemoKey({ is_demo: true }), "workspace");
  assert.equal(conversationDemoKey({ is_demo: true, demo_key: null }), "workspace");
  assert.equal(conversationDemoKey({ is_demo: false, demo_key: "shamil" }), null);
  assert.equal(conversationDemoKey({}), null);
  assert.equal(conversationDemoKey(undefined), null);
  assert.ok(isDemoKey("shamil") && isDemoKey("workspace"));
  assert.ok(!isDemoKey("") && !isDemoKey(null) && !isDemoKey(1));
});

test("hydrate: the legacy boolean means the ORIGINAL demo only", () => {
  assert.deepEqual(hiddenDemoKeysFromPreferences({ demo_conversation_hidden: true }), ["workspace"]);
  assert.deepEqual(hiddenDemoKeysFromPreferences({ demo_conversation_hidden: false }), []);
  assert.deepEqual(hiddenDemoKeysFromPreferences({}), []);
  assert.deepEqual(hiddenDemoKeysFromPreferences(null), []);
  assert.deepEqual(hiddenDemoKeysFromPreferences(undefined), []);
});

test("hydrate: the list, cleaned, merged with the legacy boolean", () => {
  assert.deepEqual(hiddenDemoKeysFromPreferences({ hidden_demo_keys: ["shamil"] }), ["shamil"]);
  assert.deepEqual(
    hiddenDemoKeysFromPreferences({ hidden_demo_keys: ["shamil"], demo_conversation_hidden: true }),
    ["shamil", "workspace"],
  );
  assert.deepEqual(
    hiddenDemoKeysFromPreferences({
      hidden_demo_keys: ["workspace", "workspace", "nope", 3, null],
      demo_conversation_hidden: true,
    }),
    ["workspace"],
  );
  assert.deepEqual(hiddenDemoKeysFromPreferences({ hidden_demo_keys: "shamil" }), []);
});

test("hide: adds once; the PATCH keeps the legacy boolean for the original demo", () => {
  const none: readonly ("workspace" | "shamil")[] = [];
  const one = withHiddenDemoKey(none, "shamil");
  assert.deepEqual(one, ["shamil"]);
  assert.equal(withHiddenDemoKey(one, "shamil"), one);
  assert.deepEqual(hiddenDemoKeysPatch(one), { hidden_demo_keys: ["shamil"] });
  const both = withHiddenDemoKey(one, "workspace");
  assert.deepEqual(hiddenDemoKeysPatch(both), {
    hidden_demo_keys: ["shamil", "workspace"],
    demo_conversation_hidden: true,
  });
  // A round trip reads back what was written.
  assert.deepEqual(hiddenDemoKeysFromPreferences(hiddenDemoKeysPatch(both)), ["shamil", "workspace"]);
});

test("filter: only the hidden demo leaves; ordinary rows never do", () => {
  const shamil = { is_demo: true, demo_key: "shamil" as const };
  const original = { is_demo: true, demo_key: "workspace" as const };
  const legacyOriginal = { is_demo: true };
  const mine = { is_demo: false };
  // An account that hid the original before there were two demos.
  const hidden = hiddenDemoKeysFromPreferences({ demo_conversation_hidden: true });
  assert.equal(isHiddenDemo(shamil, hidden), false);
  assert.equal(isHiddenDemo(original, hidden), true);
  assert.equal(isHiddenDemo(legacyOriginal, hidden), true);
  assert.equal(isHiddenDemo(mine, ["workspace", "shamil"]), false);
  assert.equal(isHiddenDemo(shamil, ["shamil"]), true);
  assert.equal(isHiddenDemo(original, ["shamil"]), false);
});
