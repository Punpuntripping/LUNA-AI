import assert from "node:assert/strict";
import { test } from "node:test";

import { useTourStore } from "../tour-store";

/**
 * The «الخيوط» pane request: the tour's stands for its step; the chat's «افتح
 * المصادر» row asks once (`once`), and the «الملفات» tab clears it when served.
 *
 * Run:  cd frontend && npx tsx --test stores/__tests__/tour-store-pane-request.test.ts
 */

test("a tour request carries no `once`; each request is a new value", () => {
  const store = useTourStore.getState();
  store.requestPaneThreads("c1");
  const first = useTourStore.getState().paneRequest;
  assert.ok(first);
  assert.equal(first.conversationId, "c1");
  assert.equal(first.view, "threads");
  assert.equal("once" in first, false);

  store.requestPaneThreads("c1");
  const second = useTourStore.getState().paneRequest;
  assert.ok(second && second.seq > first.seq);
  store.clearPaneRequest();
});

test("the chat's request is marked once and clears like any other", () => {
  const store = useTourStore.getState();
  store.requestPaneThreads("c2", { once: true });
  const req = useTourStore.getState().paneRequest;
  assert.ok(req);
  assert.equal(req.conversationId, "c2");
  assert.equal(req.once, true);
  store.clearPaneRequest();
  assert.equal(useTourStore.getState().paneRequest, null);
});
