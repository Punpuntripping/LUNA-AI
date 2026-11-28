/// <reference types="node" />
import assert from "node:assert/strict";
import { describe, test } from "node:test";

import { createFontScaleStore, FONT_SCALE_SETTLE_MS } from "../font-scale";

function fakeWindow(initial: number) {
  let fontScale = initial;
  const handlers = new Set<() => void>();
  let listens = 0;
  return {
    source: {
      read: () => fontScale,
      listen: (onChange: () => void) => {
        listens += 1;
        handlers.add(onChange);
        return () => handlers.delete(onChange);
      },
    },
    /** A Dimensions «change» (a width-only change keeps the font scale). */
    change(next: number = fontScale) {
      fontScale = next;
      handlers.forEach((h) => h());
    },
    listens: () => listens,
  };
}

/** Manual clock for the settle wait. */
function fakeTimers() {
  let now = 0;
  let nextId = 0;
  const queue = new Map<number, { at: number; fn: () => void }>();
  return {
    timers: {
      set: (fn: () => void, ms: number) => {
        nextId += 1;
        queue.set(nextId, { at: now + ms, fn });
        return nextId;
      },
      clear: (handle: unknown) => {
        queue.delete(handle as number);
      },
    },
    advance(ms: number) {
      now += ms;
      for (const [id, timer] of [...queue.entries()].sort((a, b) => a[1].at - b[1].at)) {
        if (timer.at > now) break;
        queue.delete(id);
        timer.fn();
      }
    },
    pending: () => queue.size,
  };
}

const SETTLE = FONT_SCALE_SETTLE_MS;

describe("createFontScaleStore", () => {
  test("snapshot = the OS font scale, read lazily", () => {
    const w = fakeWindow(1.3);
    const store = createFontScaleStore(w.source);
    assert.equal(store.getSnapshot(), 1.3);
    assert.equal(w.listens(), 0, "nothing listens before a subscriber");
  });

  test("a font-scale change is published only once it has settled — not a width change", () => {
    const w = fakeWindow(1);
    const t = fakeTimers();
    const store = createFontScaleStore(w.source, { timers: t.timers });
    let heard = 0;
    store.subscribe(() => heard++);
    w.change();
    assert.equal(t.pending(), 0, "a width-only change schedules nothing");
    w.change(1.3);
    assert.equal(heard, 0, "not before the native side has the new scale");
    assert.equal(store.getSnapshot(), 1, "the UI is still laid out at the old scale");
    t.advance(SETTLE - 1);
    assert.equal(heard, 0);
    t.advance(1);
    assert.equal(heard, 1);
    assert.equal(store.getSnapshot(), 1.3);
    w.change(1.3);
    t.advance(SETTLE);
    assert.equal(heard, 1, "the same scale again is no change");
  });

  test("changes in quick succession restart the wait and publish the last scale once", () => {
    const w = fakeWindow(1);
    const t = fakeTimers();
    const store = createFontScaleStore(w.source, { timers: t.timers });
    let heard = 0;
    store.subscribe(() => heard++);
    w.change(1.15);
    t.advance(SETTLE - 100);
    w.change(1.3);
    t.advance(SETTLE - 100);
    assert.equal(heard, 0, "the second change restarted the wait");
    t.advance(100);
    assert.equal(heard, 1);
    assert.equal(store.getSnapshot(), 1.3);
  });

  test("there and back before it settles: nothing to remount", () => {
    const w = fakeWindow(1);
    const t = fakeTimers();
    const store = createFontScaleStore(w.source, { timers: t.timers });
    let heard = 0;
    store.subscribe(() => heard++);
    w.change(1.3);
    w.change(1);
    assert.equal(t.pending(), 0);
    t.advance(SETTLE);
    assert.equal(heard, 0);
    assert.equal(store.getSnapshot(), 1);
  });

  test("a custom settle wait", () => {
    const w = fakeWindow(1);
    const t = fakeTimers();
    const store = createFontScaleStore(w.source, { timers: t.timers, settleMs: 50 });
    let heard = 0;
    store.subscribe(() => heard++);
    w.change(0.85);
    t.advance(50);
    assert.equal(heard, 1);
    assert.equal(store.getSnapshot(), 0.85);
  });

  test("one source listener for every subscriber; an unsubscribed one hears nothing", () => {
    const w = fakeWindow(1);
    const t = fakeTimers();
    const store = createFontScaleStore(w.source, { timers: t.timers });
    let a = 0;
    let b = 0;
    const offA = store.subscribe(() => a++);
    store.subscribe(() => b++);
    assert.equal(w.listens(), 1);
    offA();
    w.change(1.15);
    t.advance(SETTLE);
    assert.deepEqual([a, b], [0, 1]);
  });

  test("a change before the first subscriber is picked up when it subscribes", () => {
    const w = fakeWindow(1);
    const store = createFontScaleStore(w.source);
    assert.equal(store.getSnapshot(), 1);
    w.change(1.3);
    store.subscribe(() => undefined);
    assert.equal(store.getSnapshot(), 1.3);
  });
});
