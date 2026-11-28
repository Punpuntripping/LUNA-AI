// TanStack Query keys of «الملفات» — the same shapes as the web's
// `fileKeys` (frontend/hooks/use-files.ts) and `workspaceItemFileRefKeys`
// (frontend/hooks/use-workspace-item-file-refs.ts). No React here, so
// non-component code (an upload finishing, a send) can invalidate them.

export const fileKeys = {
  all: ["files"] as const,
  /** `GET /files/status` — per account (a user switch never reads the last one's). */
  status: (userId: string | null) => [...fileKeys.all, "status", userId] as const,
  /** `GET /files` — ONE list per user; type filter + search run on the client. */
  list: () => [...fileKeys.all, "list"] as const,
  /** `GET /files/{item_id}`. */
  detail: (itemId: string) => [...fileKeys.all, "detail", itemId] as const,
  /** `GET /files/angle-maps[?conversation_id]` — `"all"` = every conversation (/files). */
  angleMapList: (conversationId?: string | null) => [...fileKeys.all, "angle-maps", conversationId ?? "all"] as const,
  /** `GET /files/angle-maps/{map_id}`. */
  angleMap: (mapId: string) => [...fileKeys.all, "angle-map", mapId] as const,
};

/** «من مستنداتك» — a report's file refs. Its own root (like the web), so a broad
 *  `workspace` invalidation never refetches these write-once rows. */
export const workspaceItemFileRefKeys = {
  all: ["workspace-item-file-refs"] as const,
  byItem: (itemId: string) => [...workspaceItemFileRefKeys.all, itemId] as const,
  section: (itemId: string, ref: string) => [...workspaceItemFileRefKeys.all, itemId, "section", ref] as const,
};
