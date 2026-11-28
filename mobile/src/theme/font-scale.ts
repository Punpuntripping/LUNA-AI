import { useSyncExternalStore } from "react";

// The OS font scale the UI is laid out for, as a tiny store: AppText keys its
// Text by it and every screen's content remounts on it (FontScaleBoundary).
// Pure — the RN `Dimensions` binding and the timers are passed in, so
// `npm test` covers it.
//
// Why (QA 2026-11-28 F2 / F2b): `fontScale` is in the Activity's
// `configChanges` (plugins/with-android-config-changes.js), so a system
// font-size change keeps the app running. RN then re-measures every text on
// the native side (SurfaceHandler `dirtyMeasurableNodes`, run when the surface
// is next measured), but React never receives those clones
// (`updateRuntimeShadowNodeReferencesOnCommit` is off): the next JS commit
// brings back React's own nodes, laid out at the OLD scale, while Android
// draws their spans at the new one — cut lines, «WI-», «ريح», a gap under a
// paragraph. Only nodes React creates afresh are right, and only once the
// surface itself has the new scale: the JS `Dimensions` change
// (DeviceInfoModule.onHostResume) can land BEFORE the surface's next measure,
// and a Text remounted then is served the old-scale size from the text
// measure cache. So a change is published only after it has settled
// (FONT_SCALE_SETTLE_MS) — whatever remounts on it is measured like a cold
// start.

/** The surface takes the new scale on its next measure pass, a frame or two
 *  after the app resumes; this leaves a wide margin. */
export const FONT_SCALE_SETTLE_MS = 500;

export interface FontScaleSource {
  /** The OS font scale now. */
  read: () => number;
  /** Calls back on any window-metrics change; returns the unsubscribe. */
  listen: (onChange: () => void) => () => void;
}

export interface FontScaleTimers {
  set: (fn: () => void, ms: number) => unknown;
  clear: (handle: unknown) => void;
}

export interface FontScaleStoreOptions {
  settleMs?: number;
  timers?: FontScaleTimers;
}

export interface FontScaleStore {
  subscribe: (listener: () => void) => () => void;
  getSnapshot: () => number;
}

const defaultTimers: FontScaleTimers = {
  set: (fn, ms) => setTimeout(fn, ms),
  clear: (handle) => clearTimeout(handle as ReturnType<typeof setTimeout>),
};

/** One `source` listener for every subscriber (opened on the first, kept for
 *  the app's life); subscribers hear a changed font scale only — not a width
 *  or density change — and only `settleMs` after the last change. */
export function createFontScaleStore(source: FontScaleSource, options: FontScaleStoreOptions = {}): FontScaleStore {
  const settleMs = options.settleMs ?? FONT_SCALE_SETTLE_MS;
  const timers = options.timers ?? defaultTimers;
  const listeners = new Set<() => void>();
  /** The published scale — what the mounted UI was laid out for. */
  let value: number | null = null;
  let listening = false;
  let pending: unknown = null;

  const publish = () => {
    pending = null;
    const next = source.read();
    if (next === value) return;
    value = next;
    listeners.forEach((listener) => listener());
  };
  const onChange = () => {
    // Every change restarts the wait; the publish reads the scale it lands on.
    if (pending !== null) timers.clear(pending);
    pending = null;
    // Back to the scale the UI already has (a quick there-and-back): React's
    // nodes were measured at it, nothing to redo.
    if (source.read() === value) return;
    pending = timers.set(publish, settleMs);
  };

  return {
    subscribe: (listener) => {
      if (!listening) {
        listening = true;
        value = source.read();
        source.listen(onChange);
      }
      listeners.add(listener);
      return () => {
        listeners.delete(listener);
      };
    },
    getSnapshot: () => {
      if (value === null) value = source.read();
      return value;
    },
  };
}

export function useFontScale(store: FontScaleStore): number {
  return useSyncExternalStore(store.subscribe, store.getSnapshot);
}
