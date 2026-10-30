/// <reference types="node" />
import assert from "node:assert/strict";
import { describe, test } from "node:test";

import type { SubscriptionState } from "@contracts";

import { ACTIVATION_POLL_MS, ACTIVATION_TIMEOUT_MS, planActivated, waitForActivation, type ActivationDeps } from "../activation";

const NOW = Date.parse("2026-10-28T12:00:00Z");
const FUTURE = "2026-11-28T12:00:00+00:00";

function sub(plan_id: string | null, expires_at: string | null = FUTURE): SubscriptionState {
  return { plan_id, plan_name_ar: null, expires_at, source: "apple", cancellable: false, renewal_cancelled_at: null, managed_by: "apple" };
}

function deps(syncResult: () => Promise<SubscriptionState>, reads: (() => Promise<SubscriptionState>)[]) {
  let clock = NOW;
  let readCount = 0;
  const d: ActivationDeps = {
    sync: syncResult,
    read: async () => {
      const next = reads[Math.min(readCount, reads.length - 1)];
      readCount += 1;
      return next();
    },
    now: () => clock,
    sleep: async (ms) => {
      clock += ms;
    },
  };
  return { d, reads: () => readCount, elapsed: () => clock - NOW };
}

describe("waitForActivation", () => {
  test("the reconcile already shows the plan → activated, no polling", async () => {
    const h = deps(async () => sub("pro"), [async () => sub("free")]);
    const out = await waitForActivation("pro", null, h.d);
    assert.equal(out.activated, true);
    assert.equal(h.reads(), 0);
  });

  test("reconcile refused → polls the plain read until the plan shows", async () => {
    const h = deps(
      async () => {
        throw new Error("503");
      },
      [async () => sub("free"), async () => sub("max")],
    );
    const out = await waitForActivation("max", null, h.d);
    assert.equal(out.activated, true);
    assert.equal(out.state?.plan_id, "max");
    assert.equal(h.reads(), 2);
  });

  test("never shows → pending within 20 s (reads every 2 s)", async () => {
    const h = deps(async () => sub("free"), [async () => sub("free")]);
    const out = await waitForActivation("pro", null, h.d);
    assert.equal(out.activated, false);
    assert.equal(out.state?.plan_id, "free");
    assert.ok(h.elapsed() <= ACTIVATION_TIMEOUT_MS);
    assert.equal(h.reads(), ACTIVATION_TIMEOUT_MS / ACTIVATION_POLL_MS);
  });

  test("failed reads are retried, not fatal", async () => {
    const h = deps(async () => sub("free"), [
      async () => {
        throw new Error("offline");
      },
      async () => sub("pro"),
    ]);
    assert.equal((await waitForActivation("pro", null, h.d)).activated, true);
  });
});

describe("planActivated", () => {
  test("the plan must match and be running", () => {
    assert.equal(planActivated(sub("pro"), "pro", null, NOW), true);
    assert.equal(planActivated(sub("pro", null), "pro", null, NOW), true);
    assert.equal(planActivated(sub("pro", "2026-10-01T00:00:00Z"), "pro", null, NOW), false);
    assert.equal(planActivated(sub("max"), "pro", null, NOW), false);
  });

  test("Basic bought again (stacks): the expiry must move", () => {
    const before = sub("basic", "2026-10-30T00:00:00Z");
    assert.equal(planActivated(sub("basic", "2026-10-30T00:00:00Z"), "basic", before, NOW), false);
    assert.equal(planActivated(sub("basic", "2026-11-06T00:00:00Z"), "basic", before, NOW), true);
  });
});
