/// <reference types="node" />
import assert from "node:assert/strict";
import { describe, test } from "node:test";

import type { AppOffersResponse, SubscriptionState } from "@contracts";

import {
  basicEndedStorageKey,
  basicEndedTermKey,
  CHECK_MIN_INTERVAL_MS,
  createBasicEndedPrompt,
  type BasicEndedDeps,
} from "../basic-ended";

const USER = "6f1c2b9e-1d2a-4c5b-9e8f-0a1b2c3d4e5f";
const ENDED: Pick<SubscriptionState, "plan_id" | "expires_at"> = { plan_id: "basic", expires_at: "2026-10-27T09:00:00+00:00" };
const TERM = "basic|2026-10-27T09:00:00+00:00";

interface Harness {
  deps: BasicEndedDeps;
  opened: () => number;
  store: Map<string, string>;
  calls: { offers: number };
  setNow: (ms: number) => void;
}

function harness(over: Partial<BasicEndedDeps> = {}, prompt: AppOffersResponse["prompt"] = "basic_ended"): Harness {
  let opens = 0;
  let now = 1_000_000;
  const store = new Map<string, string>();
  const calls = { offers: 0 };
  const deps: BasicEndedDeps = {
    getOffers: async () => {
      calls.offers += 1;
      return { enabled: true, prompt };
    },
    getSubscription: async () => ENDED,
    readShown: async (userId) => store.get(userId) ?? null,
    writeShown: async (userId, key) => {
      store.set(userId, key);
    },
    stillWanted: () => true,
    open: () => {
      opens += 1;
    },
    now: () => now,
    ...over,
  };
  return { deps, opened: () => opens, store, calls, setNow: (ms) => (now = ms) };
}

describe("basicEndedTermKey / basicEndedStorageKey", () => {
  test("plan + term end; no end → no key", () => {
    assert.equal(basicEndedTermKey(ENDED), TERM);
    assert.equal(basicEndedTermKey({ plan_id: "basic", expires_at: null }), null);
    assert.equal(basicEndedTermKey({ plan_id: null, expires_at: " " }), null);
  });

  test("one SecureStore key per user, only for a key-safe id", () => {
    assert.equal(basicEndedStorageKey(USER), `rayhan.paywall.basic_ended.${USER}`);
    assert.equal(basicEndedStorageKey("a/b"), null);
    assert.equal(basicEndedStorageKey(""), null);
  });
});

describe("createBasicEndedPrompt", () => {
  test("opens once for an ended term and remembers it", async () => {
    const h = harness();
    const prompt = createBasicEndedPrompt(h.deps);
    assert.equal(await prompt.check(USER), true);
    assert.equal(h.opened(), 1);
    assert.equal(h.store.get(USER), TERM);
  });

  test("never twice in one session, however often the app returns", async () => {
    const h = harness();
    const prompt = createBasicEndedPrompt(h.deps);
    await prompt.check(USER);
    h.setNow(10_000_000);
    h.store.clear();
    assert.equal(await prompt.check(USER), false);
    assert.equal(h.opened(), 1);
  });

  test("the same term already shown (an earlier session) → no paywall, no more checks", async () => {
    const h = harness();
    h.store.set(USER, TERM);
    const prompt = createBasicEndedPrompt(h.deps);
    assert.equal(await prompt.check(USER), false);
    h.setNow(10_000_000);
    await prompt.check(USER);
    assert.equal(h.opened(), 0);
    assert.equal(h.calls.offers, 1);
  });

  test("a NEW Basic term that ended earns one more prompt", async () => {
    const h = harness();
    h.store.set(USER, "basic|2026-09-01T00:00:00+00:00");
    assert.equal(await createBasicEndedPrompt(h.deps).check(USER), true);
    assert.equal(h.store.get(USER), TERM);
  });

  test("no prompt from the server, or the switch off → nothing", async () => {
    const none = harness({}, null);
    assert.equal(await createBasicEndedPrompt(none.deps).check(USER), false);
    const off = harness({ getOffers: async () => ({ enabled: false, prompt: "basic_ended" }) });
    assert.equal(await createBasicEndedPrompt(off.deps).check(USER), false);
    assert.equal(none.opened() + off.opened(), 0);
  });

  test("checks are throttled; a quiet answer is asked again later", async () => {
    let prompt: AppOffersResponse["prompt"] = null;
    const h = harness({
      getOffers: async () => {
        h.calls.offers += 1;
        return { enabled: true, prompt };
      },
    });
    const p = createBasicEndedPrompt(h.deps);
    await p.check(USER);
    prompt = "basic_ended";
    assert.equal(await p.check(USER), false);
    assert.equal(h.calls.offers, 1);
    h.setNow(1_000_000 + CHECK_MIN_INTERVAL_MS);
    assert.equal(await p.check(USER), true);
  });

  test("concurrent checks (two foregrounds) open at most once", async () => {
    const h = harness();
    const p = createBasicEndedPrompt(h.deps);
    const results = await Promise.all([p.check(USER), p.check(USER)]);
    assert.deepEqual(results.sort(), [false, true]);
    assert.equal(h.opened(), 1);
  });

  test("fails closed: unreadable flag, failed request, no term, not wanted any more", async () => {
    const unreadable = harness({
      readShown: async () => {
        throw new Error("keychain");
      },
    });
    assert.equal(await createBasicEndedPrompt(unreadable.deps).check(USER), false);
    const offline = harness({
      getOffers: async () => {
        throw new Error("network");
      },
    });
    assert.equal(await createBasicEndedPrompt(offline.deps).check(USER), false);
    const noTerm = harness({ getSubscription: async () => ({ plan_id: null, expires_at: null }) });
    assert.equal(await createBasicEndedPrompt(noTerm.deps).check(USER), false);
    const signedOut = harness({ stillWanted: () => false });
    assert.equal(await createBasicEndedPrompt(signedOut.deps).check(USER), false);
    assert.equal(unreadable.opened() + offline.opened() + noTerm.opened() + signedOut.opened(), 0);
    assert.equal(signedOut.store.size, 0);
  });
});
