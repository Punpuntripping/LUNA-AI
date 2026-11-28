/// <reference types="node" />
import assert from "node:assert/strict";
import { describe, test } from "node:test";

import {
  INITIAL_KEYBOARD_FROZEN,
  KEYBOARD_OPEN_WAIT_MS,
  keyboardFrozenAfter,
  type KeyboardFreezeEvent,
} from "../keyboard-freeze";

const run = (events: KeyboardFreezeEvent[], from = INITIAL_KEYBOARD_FROZEN) =>
  events.reduce((frozen, event) => keyboardFrozenAfter(frozen, event), from);

describe("keyboardFrozenAfter (QA F1b)", () => {
  test("frozen before any keyboard: a modal over the chat finds the list already frozen", () => {
    assert.equal(INITIAL_KEYBOARD_FROZEN, true);
    assert.equal(run([{ kind: "modalShown", keyboardVisible: false }]), true);
  });

  test("the composer's focus unfreezes; the hide's end freezes again", () => {
    assert.equal(run([{ kind: "inputFocus" }]), false);
    // Blur at the start of the hide: the keyboard is still up — the list must
    // still see the hide (padding reset).
    assert.equal(run([{ kind: "inputFocus" }, { kind: "inputBlur", keyboardVisible: true }]), false);
    assert.equal(
      run([{ kind: "inputFocus" }, { kind: "inputBlur", keyboardVisible: true }, { kind: "keyboardDidHide" }]),
      true,
    );
  });

  test("a blur with no keyboard up (hardware keyboard, IME never shown) freezes at once", () => {
    assert.equal(run([{ kind: "inputFocus" }, { kind: "inputBlur", keyboardVisible: false }]), true);
  });

  test("a focus / press that brings no keyboard is frozen over when the wait runs out", () => {
    assert.equal(KEYBOARD_OPEN_WAIT_MS > 0, true);
    assert.equal(run([{ kind: "inputFocus" }, { kind: "openWaitOver", keyboardVisible: false }]), true);
    // The keyboard came (or is still animating in): keep following it.
    assert.equal(run([{ kind: "inputFocus" }, { kind: "openWaitOver", keyboardVisible: true }]), false);
    // It came and went already: the hide froze, the wait changes nothing.
    assert.equal(
      run([{ kind: "inputFocus" }, { kind: "keyboardDidHide" }, { kind: "openWaitOver", keyboardVisible: false }]),
      true,
    );
  });

  test("focus moving from the composer to the inline editor keeps the list following", () => {
    assert.equal(
      run([{ kind: "inputFocus" }, { kind: "inputBlur", keyboardVisible: false }, { kind: "inputFocus" }]),
      false,
    );
  });

  test("a modal over an open keyboard waits for its hide; one without a keyboard freezes", () => {
    const typing = run([{ kind: "inputFocus" }]);
    assert.equal(keyboardFrozenAfter(typing, { kind: "modalShown", keyboardVisible: true }), false);
    assert.equal(keyboardFrozenAfter(typing, { kind: "modalShown", keyboardVisible: false }), true);
  });

  test("the modal re-sync's synthetic keyboardDidHide only ever freezes", () => {
    assert.equal(run([{ kind: "keyboardDidHide" }]), true);
    assert.equal(run([{ kind: "inputFocus" }, { kind: "keyboardDidHide" }]), true);
  });
});
