import { router } from "expo-router";
import { useEffect, type ReactNode } from "react";

import { useFilesStatus } from "@/files/use-files";

/**
 * The per-user gate of the «الملفات» screens (web FilesFeatureGate): nothing
 * renders until `GET /files/status` has answered — neither the screen nor the
 * exit flashes first — and with the feature off for THIS user (or the status
 * call failed, or a `/files` call just said FEATURE_OFF) the screen leaves:
 * back where the user came from, else home. The web answers not-found there;
 * the app has no not-found screen to show instead.
 */
export function FilesFeatureGate({ children }: { children: ReactNode }) {
  const { enabled, settled } = useFilesStatus();
  const off = settled && !enabled;
  useEffect(() => {
    if (!off) return;
    if (router.canGoBack()) router.back();
    else router.replace("/");
  }, [off]);
  if (!settled || !enabled) return null;
  return <>{children}</>;
}
