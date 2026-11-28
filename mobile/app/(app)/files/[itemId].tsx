import { Redirect, useLocalSearchParams } from "expo-router";

import { AppText } from "@/components/AppText";
import { Screen } from "@/components/Screen";
import { FILES_COPY } from "@/files/copy";

/** `/files/{itemId}` — one library file (web app/files/[itemId]/page.tsx).
 *  PLACEHOLDER (plan 10 P0): WP-B replaces the body with the file viewer. */
export default function LibraryFileRoute() {
  const { itemId } = useLocalSearchParams<{ itemId: string }>();
  if (typeof itemId !== "string" || !itemId) return <Redirect href="/" />;
  return (
    <Screen scroll={false} centred>
      <AppText variant="lg" weight={600} align="center">
        {FILES_COPY.pageTitle}
      </AppText>
    </Screen>
  );
}
