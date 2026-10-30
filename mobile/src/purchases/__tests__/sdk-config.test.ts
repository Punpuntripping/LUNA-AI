/// <reference types="node" />
import assert from "node:assert/strict";
import { describe, test } from "node:test";

import type { ManagedBy, SubscriptionState } from "@contracts";

import { selectRevenueCatKey } from "../keys";
import { createLaunchSync, LAUNCH_SYNC_MIN_INTERVAL_MS, type LaunchSyncDeps } from "../launch-sync";

describe("RevenueCat key selection", () => {
  const keys = { ios: "appl_ios", android: "goog_android", test: "test_store" };

  test("the Test Store key only in a development (__DEV__) bundle", () => {
    assert.deepEqual(selectRevenueCatKey({ platform: "ios", dev: true, ...keys }), { apiKey: "test_store", testStore: true });
    assert.deepEqual(selectRevenueCatKey({ platform: "ios", dev: false, ...keys }), { apiKey: "appl_ios", testStore: false });
    assert.deepEqual(selectRevenueCatKey({ platform: "android", dev: false, ...keys }), {
      apiKey: "goog_android",
      testStore: false,
    });
  });

  test("a test_ key in a platform slot is refused in release (it would crash the app)", () => {
    assert.equal(selectRevenueCatKey({ platform: "ios", dev: false, ios: "test_oops" }), null);
    assert.deepEqual(selectRevenueCatKey({ platform: "ios", dev: true, ios: "test_oops" }), { apiKey: "test_oops", testStore: true });
  });

  test("no key → null (purchases stay unavailable)", () => {
    assert.equal(selectRevenueCatKey({ platform: "android", dev: false }), null);
    assert.equal(selectRevenueCatKey({ platform: "android", dev: false, android: "  ", test: "test_x" }), null);
  });
});

describe("launch sync", () => {
  const USER = "6f1c2b9e-1d2a-4c5b-9e8f-0a1b2c3d4e5f";
  const state = (managed_by: ManagedBy): SubscriptionState => ({
    plan_id: "pro",
    plan_name_ar: "الاحترافية",
    expires_at: "2026-11-28T00:00:00Z",
    source: managed_by === "moyasar" ? "payment" : managed_by,
    cancellable: false,
    renewal_cancelled_at: null,
    managed_by,
  });

  function harness(managed: ManagedBy, over: Partial<LaunchSyncDeps> = {}) {
    let now = 1_000_000;
    const calls = { read: 0, sync: 0, stored: 0, errors: [] as string[] };
    const deps: LaunchSyncDeps = {
      readSubscription: async () => {
        calls.read += 1;
        return state(managed);
      },
      sync: async () => {
        calls.sync += 1;
        return state(managed);
      },
      store: () => {
        calls.stored += 1;
      },
      stillCurrent: () => true,
      onError: (stage) => {
        calls.errors.push(stage);
      },
      now: () => now,
      ...over,
    };
    return { sync: createLaunchSync(deps), calls, advance: (ms: number) => (now += ms) };
  }

  test("store-managed (apple / google) → reconcile once and cache the result", async () => {
    for (const managed of ["apple", "google"] as const) {
      const h = harness(managed);
      assert.equal(await h.sync.run(USER), true);
      assert.deepEqual([h.calls.sync, h.calls.stored], [1, 1]);
    }
  });

  test("free / web users never reconcile", async () => {
    for (const managed of [null, "moyasar"] as const) {
      const h = harness(managed);
      assert.equal(await h.sync.run(USER), false);
      assert.equal(h.calls.sync, 0);
    }
  });

  test("debounced per user; again after the interval", async () => {
    const h = harness("apple");
    await h.sync.run(USER);
    assert.equal(await h.sync.run(USER), false);
    assert.equal(h.calls.read, 1);
    h.advance(LAUNCH_SYNC_MIN_INTERVAL_MS);
    assert.equal(await h.sync.run(USER), true);
    assert.equal(h.calls.sync, 2);
  });

  test("one at a time", async () => {
    const h = harness("google");
    const [a, b] = await Promise.all([h.sync.run(USER), h.sync.run("other-user")]);
    assert.deepEqual([a, b], [true, false]);
  });

  test("signed out meanwhile → no reconcile; failures are quiet stages", async () => {
    const gone = harness("apple", { stillCurrent: () => false });
    assert.equal(await gone.sync.run(USER), false);
    assert.equal(gone.calls.sync, 0);

    const readFails = harness("apple", {
      readSubscription: async () => {
        throw new Error("offline");
      },
    });
    assert.equal(await readFails.sync.run(USER), false);
    assert.deepEqual(readFails.calls.errors, ["read"]);

    const syncFails = harness("apple", {
      sync: async () => {
        throw new Error("503");
      },
    });
    assert.equal(await syncFails.sync.run(USER), false);
    assert.deepEqual(syncFails.calls.errors, ["sync"]);
  });
});
