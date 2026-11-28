import { Redirect, useLocalSearchParams } from "expo-router";

import { FilesFeatureGate } from "@/components/files/FilesFeatureGate";
import { LibraryFileScreen } from "@/components/files/LibraryFileScreen";

/** `/files/{itemId}` — one library file (web app/files/[itemId]/page.tsx). */
export default function LibraryFileRoute() {
  const { itemId } = useLocalSearchParams<{ itemId: string }>();
  if (typeof itemId !== "string" || !itemId) return <Redirect href="/" />;
  return (
    <FilesFeatureGate>
      <LibraryFileScreen key={itemId} itemId={itemId} />
    </FilesFeatureGate>
  );
}
