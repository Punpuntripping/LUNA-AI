"use client";

import { useEffect, useMemo, useState, type ReactNode } from "react";
import { useChatStore } from "@/stores/chat-store";
import { useTourStore } from "@/stores/tour-store";
import { useAngleMapList, useAngleMaps, useFilesStatus } from "@/hooks/use-files";
import { AnglesStack, FilesViewSwitch, type FilesView } from "./AnglesViews";

/**
 * The chat pane's «الملفات» tab (owner, 2026-11-24 — angle_map_ui.md rev 3):
 * when the conversation has angle maps, the switch «الخيوط» | «الملفات» shows,
 * open on «الملفات» (the file list, `children`; owner 2026-11-24); «الخيوط» =
 * its maps stacked, newest first. No maps (or the feature off for the user):
 * the file list alone, as before.
 *
 * A chat chip that highlights a file brings «الملفات» forward, so the ringed
 * card is on screen. The «البحث الشامل» tour brings «الخيوط» forward (its
 * step 2 — `tour-store`'s pane request): at once when it arrives, or on mount
 * while it stands (this tab mounts only once «الملفات» is the active tab). The
 * «الخيوط» row under an answer sends the same request, once.
 */
export function PaneFilesTab({ conversationId, children }: { conversationId: string; children: ReactNode }) {
  const { angleMaps } = useFilesStatus();
  const list = useAngleMapList(conversationId);
  const summaries = useMemo(() => (angleMaps ? list.data?.maps ?? [] : []), [angleMaps, list.data]);
  const threadsRequest = useTourStore((s) =>
    s.paneRequest?.conversationId === conversationId ? s.paneRequest.seq : null,
  );
  const [view, setView] = useState<FilesView>(() => (threadsRequest !== null ? "angles" : "files"));
  useEffect(() => {
    if (threadsRequest === null) return;
    setView("angles");
    // The chat's «الخيوط» row asks once (`once`): served — clear it, or every
    // later visit to «الملفات» would open on «الخيوط». A tour request stands.
    const tour = useTourStore.getState();
    if (tour.paneRequest?.once && tour.paneRequest.seq === threadsRequest) {
      tour.clearPaneRequest();
    }
  }, [threadsRequest]);
  // The full maps load only once «الخيوط» is chosen — «الملفات» is the default.
  const ids = useMemo(() => (view === "angles" ? summaries.map((m) => m.map_id) : []), [view, summaries]);
  const details = useAngleMaps(ids);

  const highlighted = useChatStore(
    (s) => s.workspaceByConversation[conversationId]?.highlightedItemId ?? null,
  );
  useEffect(() => {
    if (highlighted) setView("files");
  }, [highlighted]);

  if (summaries.length === 0) return <>{children}</>;

  // A map that no longer opens (stale since the list was read) is left out.
  const maps = details.flatMap((q) => (q.isError ? [] : [q.data ?? null]));
  const allFailed = details.length > 0 && details.every((q) => q.isError);

  return (
    <div>
      <div className="flex justify-center border-b border-border/60 px-2 py-2">
        <FilesViewSwitch value={view} onChange={setView} />
      </div>
      {view === "angles" ? (
        // Tour anchor `shamil-threads` («البحث الشامل» step 2). Inert attribute.
        <div data-tour="shamil-threads">
          <AnglesStack maps={maps} error={allFailed} />
        </div>
      ) : (
        children
      )}
    </div>
  );
}
