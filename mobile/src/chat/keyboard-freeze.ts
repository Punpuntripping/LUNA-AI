// When the chat list ignores keyboard events (react-native-keyboard-controller
// KeyboardChatScrollView `freeze`). Pure, so `npm test` covers it.
//
// QA 2026-11-28 F1b — on Android every RN Modal shown or dismissed makes the
// library re-sync the keyboard (ModalAttachedWatcher → syncKeyboardPosition):
// a bare onMove + onEnd of height 0 with no onStart, dispatched synchronously
// from the dialog's show/dismiss on the UI thread. An unfrozen list then
// scrolls to the offset it captured at the last keyboard open — 0 if the
// keyboard never opened, i.e. the top of the conversation. Freezing from JS
// once a modal is known to be up races that dispatch (the modal's presence
// reaches JS in an effect after the commit that mounts it) and loses.
//
// So the list is frozen BY DEFAULT, and follows the keyboard only while one of
// its own inputs owns it: the composer's / inline editor's focus or press
// (both before the IME starts animating — a press because Android's back key
// hides the keyboard but keeps the focus) unfreezes; a finished hide
// (keyboardDidHide — real, or the re-sync's own) freezes again, after the
// library has reset its padding. A focus / press that brings no keyboard
// (hardware keyboard, a press that became a scroll) is frozen over once
// KEYBOARD_OPEN_WAIT_MS has passed. No modal comes up over an unfrozen list
// without a keyboard.

/** A focus / press on the composer or the editor that has not opened a
 *  keyboard by then is not going to. */
export const KEYBOARD_OPEN_WAIT_MS = 1_500;

export type KeyboardFreezeEvent =
  /** The composer or the inline editor took focus / was pressed: its keyboard
   *  is (about to be) opening. */
  | { kind: "inputFocus" }
  /** That input lost focus; `keyboardVisible` = a keyboard is (still) up. */
  | { kind: "inputBlur"; keyboardVisible: boolean }
  /** KEYBOARD_OPEN_WAIT_MS after an `inputFocus`. */
  | { kind: "openWaitOver"; keyboardVisible: boolean }
  /** A keyboard hide finished (or the wait for one ran out). */
  | { kind: "keyboardDidHide" }
  /** A modal came up over the chat. */
  | { kind: "modalShown"; keyboardVisible: boolean };

/** No keyboard on screen yet → frozen. */
export const INITIAL_KEYBOARD_FROZEN = true;

export function keyboardFrozenAfter(frozen: boolean, event: KeyboardFreezeEvent): boolean {
  switch (event.kind) {
    case "inputFocus":
      return false;
    case "keyboardDidHide":
      return true;
    // A keyboard still up keeps the list following it until its hide ends
    // (the padding must reset); none up (a hardware keyboard, a blur before
    // the IME showed) → nothing will hide, freeze now.
    case "inputBlur":
    case "openWaitOver":
    case "modalShown":
      return event.keyboardVisible ? frozen : true;
  }
}
