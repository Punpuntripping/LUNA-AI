import { FilesFeatureGate } from "@/components/files/FilesFeatureGate";
import { FilesScreen } from "@/components/files/FilesScreen";

/** `/files` — «الملفات», the user's file library (web app/files/page.tsx).
 *  Per-user gate first (`GET /files/status`); the stack header is the layout's. */
export default function FilesRoute() {
  return (
    <FilesFeatureGate>
      <FilesScreen />
    </FilesFeatureGate>
  );
}
