import type { ComponentType } from "react";

import type { AngleMap, AngleMapSummary } from "@contracts";

/**
 * ─── INTEGRATION SLOT (WP-C «الخيوط») ───────────────────────────────────────
 *
 * Where the web shows «الخيوط» inside «الملفات» (angle_map_ui.md rev 3):
 *   - /files: the switch «الخيوط» | «الملفات» under the header once the user
 *     has a map, open on «الملفات»; «الخيوط» = the maps grouped by conversation
 *     (web `FilesViewSwitch` + `LibraryAnglesList`) — `FilesScreen`.
 *   - the pane's «الملفات» tab: the same switch when the conversation has maps;
 *     «الخيوط» = its maps stacked, newest first (web `PaneFilesTab` →
 *     `AnglesStack({maps, error})`) — `PaneFilesTab`.
 *
 * WP-B fetches (useAngleMapList / useAngleMaps), holds the view state and
 * decides when the switch shows; WP-C draws. Until Integration fills this
 * object with WP-C's components (from `./angles/…`), every slot is `null` and
 * both screens show the files alone — exactly the web with no maps.
 *
 * Contract for the components put here:
 *   - `ViewSwitch` — the two-option control; controlled (`value`, `onChange`).
 *     WP-C `FilesViewSwitch` fits as is.
 *   - `LibraryList` — /files «الخيوط»: a PLAIN view, no scroller of its own —
 *     FilesScreen puts it in its scroll view under the page header + switch.
 *     `maps` = the user's maps, newest first (never empty when mounted).
 *     WP-C `AngleMapGroups` fits as is.
 *   - `PaneStack` — pane «الخيوط» (under the fixed switch): FILLS its parent and
 *     owns the vertical scroll; `maps` = one entry per map in list order, `null`
 *     while that map loads (a map that failed is left out); `error` = every map
 *     failed. WP-C `AnglesStack` fits as is.
 * A switch shows only when `ViewSwitch` AND that screen's list slot are set.
 *
 * Integration, one edit here:
 *   import { AngleMapGroups, AnglesStack } from "./angles/AnglesViews";
 *   import { FilesViewSwitch } from "./angles/FilesViewSwitch";
 *   export const ANGLES_SLOT: AnglesSlot = { ViewSwitch: FilesViewSwitch, LibraryList: AngleMapGroups, PaneStack: AnglesStack };
 */

/** «الخيوط» | «الملفات» (web AnglesViews `FilesView`). */
export type FilesView = "angles" | "files";

export interface FilesViewSwitchSlotProps {
  value: FilesView;
  onChange: (view: FilesView) => void;
}

export interface LibraryAnglesSlotProps {
  maps: AngleMapSummary[];
}

export interface PaneAnglesSlotProps {
  maps: (AngleMap | null)[];
  error: boolean;
}

export interface AnglesSlot {
  ViewSwitch: ComponentType<FilesViewSwitchSlotProps> | null;
  LibraryList: ComponentType<LibraryAnglesSlotProps> | null;
  PaneStack: ComponentType<PaneAnglesSlotProps> | null;
}

// INTEGRATION: replace the nulls with WP-C's components (or thin adapters).
export const ANGLES_SLOT: AnglesSlot = {
  ViewSwitch: null,
  LibraryList: null,
  PaneStack: null,
};
