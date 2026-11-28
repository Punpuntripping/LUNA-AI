import { useSyncExternalStore } from "react";

// The OS font scale as a tiny store (AppText keys its Text by it). Pure — the
// RN `Dimensions` binding is passed in, so `npm test` covers it.
//
// Why: `fontScale` is in the Activity's `configChanges`
// (plugins/with-android-config-changes.js), so a system font-size change keeps
// the screen mounted and RN re-lays out the surface — but Fabric re-measures a
// paragraph only when it gets new props (ParagraphShadowNode
// `shouldNewRevisionDirtyMeasurement`). Text already on screen keeps the frame
// measured at the old scale and is drawn at the new one: cut lines, «WI-» for
// «WI-3», a one-line footer box (QA 2026-11-28 F2). A remounted Text is
// measured afresh.

export interface FontScaleSource {
  /** The OS font scale now. */
  read: () => number;
  /** Calls back on any window-metrics change; returns the unsubscribe. */
  listen: (onChange: () => void) => () => void;
}

export interface FontScaleStore {
  subscribe: (listener: () => void) => () => void;
  getSnapshot: () => number;
}

/** One `source` listener for every subscriber (opened on the first, kept for
 *  the app's life); subscribers hear a changed font scale only — not a width
 *  or density change. */
export function createFontScaleStore(source: FontScaleSource): FontScaleStore {
  const listeners = new Set<() => void>();
  let value: number | null = null;
  let listening = false;
  const onChange = () => {
    const next = source.read();
    if (next === value) return;
    value = next;
    listeners.forEach((listener) => listener());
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
