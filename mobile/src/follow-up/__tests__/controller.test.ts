/// <reference types="node" />
import assert from "node:assert/strict";
import { describe, test } from "node:test";

import { FOLLOW_UP_POLL_MAX_MS, FOLLOW_UP_POLL_MS, type FollowUpQuestion } from "@contracts";

import { ApiError } from "@/api/errors";

import { createFollowUpController, isFinalFollowUpError } from "../controller";
import { createFollowUpStore } from "../store";

function q(id: string, partial: Partial<FollowUpQuestion> = {}): FollowUpQuestion {
  return {
    question_id: id,
    message_id: null,
    text: `سؤال ${id}`,
    kind: "fact",
    priority: 2,
    options: [],
    document: "",
    seq: 1,
    status: "open",
    ...partial,
  };
}

/** A controller on a hand-driven clock: `advance(ms)` fires the due timers
 *  and lets each poll's request settle. */
function harness(options: { pollMs?: number; pollMaxMs?: number } = {}) {
  const log: string[] = [];
  const clock = { now: 0 };
  const timers: { at: number; fn: () => void; id: number }[] = [];
  let nextId = 0;
  /** What GET answers per message id; throw to simulate offline. */
  const server = new Map<string, () => FollowUpQuestion[]>();
  const controller = createFollowUpController({
    fetchForMessage: async (conversationId, messageId) => {
      log.push(`fetch:${conversationId}:${messageId}`);
      return (server.get(messageId) ?? (() => []))();
    },
    merge: (conversationId, questions, messageId) => {
      log.push(`merge:${conversationId}:${messageId}:${questions.map((x) => x.question_id).join(",")}`);
    },
    open: (conversationId, questions) => {
      log.push(`open:${conversationId}:${questions.map((x) => x.question_id).join(",")}`);
    },
    close: (conversationId) => {
      log.push(`close:${conversationId}`);
    },
    now: () => clock.now,
    setTimer: (fn, ms) => {
      const id = ++nextId;
      timers.push({ at: clock.now + ms, fn, id });
      return id;
    },
    clearTimer: (handle) => {
      const at = timers.findIndex((t) => t.id === handle);
      if (at !== -1) timers.splice(at, 1);
    },
    ...options,
  });
  const settle = async () => {
    for (let i = 0; i < 5; i++) await new Promise<void>((r) => setImmediate(r));
  };
  const advance = async (ms: number) => {
    const until = clock.now + ms;
    for (;;) {
      const due = timers.filter((t) => t.at <= until).sort((a, b) => a.at - b.at)[0];
      if (!due) break;
      timers.splice(timers.indexOf(due), 1);
      clock.now = due.at;
      due.fn();
      await settle();
    }
    clock.now = until;
  };
  return { controller, log, server, advance, timers };
}

describe("live questions", () => {
  test("into the list, then the sheet", () => {
    const h = harness();
    h.controller.questions("c1", "a1", [q("q1"), q("q2")]);
    assert.deepEqual(h.log, ["merge:c1:a1:q1,q2", "open:c1:q1,q2"]);
  });

  test("answered / closed rows are never asked; an empty event does nothing", () => {
    const h = harness();
    h.controller.questions("c1", "a1", [q("q1", { status: "answered" }), q("q2", { status: "closed" })]);
    h.controller.questions("c1", "a1", []);
    assert.deepEqual(h.log, []);
  });

  test("the sheet opens with the reply's OPEN questions only — a pending row joins the list and waits behind the pill", () => {
    const h = harness();
    h.controller.questions("c1", "a1", [q("q1"), q("q2", { status: "pending" }), q("q3")]);
    assert.deepEqual(h.log, ["merge:c1:a1:q1,q2,q3", "open:c1:q1,q3"]);
  });

  test("an event whose rows are all pending opens nothing", () => {
    const h = harness();
    h.controller.questions("c1", "a1", [q("q1", { status: "pending" })]);
    assert.deepEqual(h.log, ["merge:c1:a1:q1"]);
  });
});

describe("the late path", () => {
  test("polls every 3 s and opens the sheet when the questions land", async () => {
    const h = harness();
    h.controller.pending("c1", "a1");
    assert.equal(h.controller.pollCount(), 1);
    await h.advance(FOLLOW_UP_POLL_MS - 1);
    assert.deepEqual(h.log, []);
    await h.advance(1);
    assert.deepEqual(h.log, ["fetch:c1:a1"]);
    await h.advance(FOLLOW_UP_POLL_MS);
    assert.equal(h.log.length, 2);

    h.server.set("a1", () => [q("q1", { message_id: "a1" })]);
    await h.advance(FOLLOW_UP_POLL_MS);
    assert.deepEqual(h.log.slice(2), ["fetch:c1:a1", "merge:c1:a1:q1", "open:c1:q1"]);
    assert.equal(h.controller.pollCount(), 0);
    // …and stops.
    await h.advance(FOLLOW_UP_POLL_MS * 5);
    assert.equal(h.log.length, 5);
  });

  test("the user sent another message meanwhile → into the list, the sheet stays down", async () => {
    const h = harness();
    h.controller.pending("c1", "a1");
    await h.advance(FOLLOW_UP_POLL_MS);
    h.controller.sendStarted("c1");
    assert.deepEqual(h.log, ["fetch:c1:a1", "close:c1"]);
    h.server.set("a1", () => [q("q1")]);
    await h.advance(FOLLOW_UP_POLL_MS);
    assert.deepEqual(h.log.slice(2), ["fetch:c1:a1", "merge:c1:a1:q1"]);
  });

  test("a send in ANOTHER conversation changes nothing here", async () => {
    const h = harness();
    h.controller.pending("c1", "a1");
    h.controller.sendStarted("c2");
    h.server.set("a1", () => [q("q1")]);
    await h.advance(FOLLOW_UP_POLL_MS);
    assert.deepEqual(h.log, ["close:c2", "fetch:c1:a1", "merge:c1:a1:q1", "open:c1:q1"]);
  });

  test("gives up after 2 minutes", async () => {
    const h = harness();
    h.controller.pending("c1", "a1");
    await h.advance(FOLLOW_UP_POLL_MAX_MS + FOLLOW_UP_POLL_MS * 3);
    assert.equal(h.controller.pollCount(), 0);
    assert.equal(h.log.length, FOLLOW_UP_POLL_MAX_MS / FOLLOW_UP_POLL_MS);
    assert.ok(h.log.every((l) => l === "fetch:c1:a1"));
    assert.equal(h.timers.length, 0);
  });

  test("an offline round is just another round", async () => {
    const h = harness();
    h.server.set("a1", () => {
      throw new Error("offline");
    });
    h.controller.pending("c1", "a1");
    await h.advance(FOLLOW_UP_POLL_MS);
    assert.equal(h.controller.pollCount(), 1);
    h.server.set("a1", () => [q("q1")]);
    await h.advance(FOLLOW_UP_POLL_MS);
    assert.deepEqual(h.log.slice(-2), ["merge:c1:a1:q1", "open:c1:q1"]);
  });

  test("rows that land already pending join the list, open nothing, and end the poll", async () => {
    const h = harness();
    h.controller.pending("c1", "a1");
    h.server.set("a1", () => [q("q1", { status: "pending" }), q("q2", { status: "pending" })]);
    await h.advance(FOLLOW_UP_POLL_MS);
    assert.deepEqual(h.log, ["fetch:c1:a1", "merge:c1:a1:q1,q2"]);
    assert.equal(h.controller.pollCount(), 0);
  });

  test("landed with one open and one pending: only the open one opens", async () => {
    const h = harness();
    h.controller.pending("c1", "a1");
    h.server.set("a1", () => [q("q1", { status: "pending" }), q("q2")]);
    await h.advance(FOLLOW_UP_POLL_MS);
    assert.deepEqual(h.log, ["fetch:c1:a1", "merge:c1:a1:q1,q2", "open:c1:q2"]);
  });

  for (const status of [401, 403, 404, 422, 426]) {
    test(`a ${status} ends the poll at once — nothing will ever land`, async () => {
      const h = harness();
      h.server.set("a1", () => {
        throw new ApiError({ kind: "http", status, message: "تعذّر" });
      });
      h.controller.pending("c1", "a1");
      await h.advance(FOLLOW_UP_POLL_MS);
      assert.deepEqual(h.log, ["fetch:c1:a1"]);
      assert.equal(h.controller.pollCount(), 0);
      assert.equal(h.timers.length, 0);
      // No further request for the rest of the window.
      await h.advance(FOLLOW_UP_POLL_MAX_MS);
      assert.deepEqual(h.log, ["fetch:c1:a1"]);
    });
  }

  test("a Cloudflare 403 page (not our JSON) ends it too", async () => {
    const h = harness();
    h.server.set("a1", () => {
      throw new ApiError({ kind: "edge", status: 403, message: "تعذّر" });
    });
    h.controller.pending("c1", "a1");
    await h.advance(FOLLOW_UP_POLL_MS * 4);
    assert.deepEqual(h.log, ["fetch:c1:a1"]);
    assert.equal(h.controller.pollCount(), 0);
  });

  test("a final answer for one reply leaves another reply's poll running", async () => {
    const h = harness();
    h.server.set("a1", () => {
      throw new ApiError({ kind: "http", status: 404, message: "تعذّر" });
    });
    h.controller.pending("c1", "a1");
    h.controller.pending("c1", "a2");
    await h.advance(FOLLOW_UP_POLL_MS);
    assert.equal(h.controller.pollCount(), 1);
    h.server.set("a2", () => [q("q9")]);
    await h.advance(FOLLOW_UP_POLL_MS);
    assert.deepEqual(h.log.slice(-2), ["merge:c1:a2:q9", "open:c1:q9"]);
  });

  for (const [name, error] of [
    ["offline", new ApiError({ kind: "network", status: 0, message: "تعذّر" })],
    ["a 500", new ApiError({ kind: "http", status: 500, message: "تعذّر" })],
    ["a 503", new ApiError({ kind: "http", status: 503, message: "تعذّر" })],
    ["a 502 page", new ApiError({ kind: "edge", status: 502, message: "تعذّر" })],
    ["a 429", new ApiError({ kind: "http", status: 429, message: "تعذّر" })],
  ] as const) {
    test(`${name} keeps asking until the 2 minutes are over`, async () => {
      const h = harness();
      h.server.set("a1", () => {
        throw error;
      });
      h.controller.pending("c1", "a1");
      await h.advance(FOLLOW_UP_POLL_MS * 3);
      assert.equal(h.log.length, 3);
      assert.equal(h.controller.pollCount(), 1);
      await h.advance(FOLLOW_UP_POLL_MAX_MS);
      assert.equal(h.controller.pollCount(), 0);
      assert.equal(h.log.length, FOLLOW_UP_POLL_MAX_MS / FOLLOW_UP_POLL_MS);
      // …and a recovery inside the window still lands.
      const again = harness();
      again.server.set("a1", () => {
        throw error;
      });
      again.controller.pending("c1", "a1");
      await again.advance(FOLLOW_UP_POLL_MS * 2);
      again.server.set("a1", () => [q("q1")]);
      await again.advance(FOLLOW_UP_POLL_MS);
      assert.deepEqual(again.log.slice(-2), ["merge:c1:a1:q1", "open:c1:q1"]);
    });
  }

  test("only an HTTP answer that cannot change is final", () => {
    for (const status of [401, 403, 404, 422, 426]) {
      assert.equal(isFinalFollowUpError(new ApiError({ kind: "http", status, message: "تعذّر" })), true);
    }
    for (const status of [0, 408, 429, 500, 502, 503, 504]) {
      assert.equal(isFinalFollowUpError(new ApiError({ kind: "http", status, message: "تعذّر" })), false);
    }
    assert.equal(isFinalFollowUpError(new Error("offline")), false);
    assert.equal(isFinalFollowUpError(undefined), false);
  });

  test("asked twice for the same reply: one poll; list-only wins", async () => {
    const h = harness();
    h.controller.pending("c1", "a1");
    h.controller.pending("c1", "a1", { autoOpen: false });
    assert.equal(h.controller.pollCount(), 1);
    h.server.set("a1", () => [q("q1")]);
    await h.advance(FOLLOW_UP_POLL_MS);
    assert.deepEqual(h.log, ["fetch:c1:a1", "merge:c1:a1:q1"]);
  });

  test("a reply recovered by poll is polled into the list only", async () => {
    const h = harness();
    h.controller.pending("c1", "a1", { autoOpen: false });
    h.server.set("a1", () => [q("q1")]);
    await h.advance(FOLLOW_UP_POLL_MS);
    assert.deepEqual(h.log, ["fetch:c1:a1", "merge:c1:a1:q1"]);
  });

  test("the live event for a polled reply ends its poll", async () => {
    const h = harness();
    h.controller.pending("c1", "a1");
    h.controller.questions("c1", "a1", [q("q1")]);
    assert.equal(h.controller.pollCount(), 0);
    await h.advance(FOLLOW_UP_POLL_MS * 3);
    assert.deepEqual(h.log, ["merge:c1:a1:q1", "open:c1:q1"]);
  });

  test("reset (sign-out) stops every poll, even one whose request is in flight", async () => {
    const h = harness();
    h.controller.pending("c1", "a1");
    h.controller.pending("c2", "a2");
    h.server.set("a1", () => [q("q1")]);
    h.controller.reset();
    assert.equal(h.controller.pollCount(), 0);
    await h.advance(FOLLOW_UP_POLL_MS * 2);
    assert.deepEqual(h.log, []);
  });
});

describe("the sheet store", () => {
  test("a live sheet opens only on the chat that is on screen", () => {
    const store = createFollowUpStore();
    assert.equal(store.open("c1", [q("q1")], "live"), false);
    assert.deepEqual(store.api.getState().sheets, {});
    store.setVisible("c1");
    assert.equal(store.open("c2", [q("q1")], "live"), false);
    assert.equal(store.open("c1", [q("q1")], "live"), true);
    assert.equal(store.api.getState().sheets.c1.origin, "live");
    // Blurred (another screen on top): a later live one does not open.
    store.close("c1");
    store.clearVisible("c1");
    assert.equal(store.open("c1", [q("q2")], "live"), false);
  });

  test("the line and the pill open wherever they are tapped; nothing to ask opens nothing", () => {
    const store = createFollowUpStore();
    assert.equal(store.open("c1", [], "line"), false);
    assert.equal(store.open("c1", [q("q1")], "line"), true);
    const first = store.api.getState().sheets.c1.seq;
    assert.equal(store.open("c1", [q("q1"), q("q2")], "pill"), true);
    // A new opening = a new sheet (the screen remounts it by `seq`).
    assert.ok(store.api.getState().sheets.c1.seq > first);
    assert.equal(store.api.getState().sheets.c1.questions.length, 2);
  });

  test("an opening holds at most ten questions; close and reset drop it", () => {
    const store = createFollowUpStore();
    store.open(
      "c1",
      Array.from({ length: 14 }, (_, i) => q(`q${i}`)),
      "pill",
    );
    assert.equal(store.api.getState().sheets.c1.questions.length, 10);
    const before = store.api.getState();
    store.close("c2");
    assert.equal(store.api.getState(), before);
    store.close("c1");
    assert.deepEqual(store.api.getState().sheets, {});
    store.setVisible("c1");
    store.open("c1", [q("q1")], "live");
    store.reset();
    assert.deepEqual(store.api.getState().sheets, {});
    assert.equal(store.open("c1", [q("q1")], "live"), false);
  });

  test("clearVisible only clears its own conversation", () => {
    const store = createFollowUpStore();
    store.setVisible("c2");
    store.clearVisible("c1");
    assert.equal(store.open("c2", [q("q1")], "live"), true);
  });
});
