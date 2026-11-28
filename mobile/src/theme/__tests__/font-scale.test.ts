/// <reference types="node" />
import assert from "node:assert/strict";
import { describe, test } from "node:test";

import { createFontScaleStore } from "../font-scale";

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

describe("createFontScaleStore", () => {
  test("snapshot = the OS font scale, read lazily", () => {
    const w = fakeWindow(1.3);
    const store = createFontScaleStore(w.source);
    assert.equal(store.getSnapshot(), 1.3);
    assert.equal(w.listens(), 0, "nothing listens before a subscriber");
  });

  test("subscribers hear a font-scale change only — not a width change", () => {
    const w = fakeWindow(1);
    const store = createFontScaleStore(w.source);
    let heard = 0;
    store.subscribe(() => heard++);
    w.change();
    assert.equal(heard, 0);
    w.change(1.3);
    assert.equal(heard, 1);
    assert.equal(store.getSnapshot(), 1.3);
    w.change(1.3);
    assert.equal(heard, 1);
  });

  test("one source listener for every subscriber; an unsubscribed one hears nothing", () => {
    const w = fakeWindow(1);
    const store = createFontScaleStore(w.source);
    let a = 0;
    let b = 0;
    const offA = store.subscribe(() => a++);
    store.subscribe(() => b++);
    assert.equal(w.listens(), 1);
    offA();
    w.change(1.15);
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
