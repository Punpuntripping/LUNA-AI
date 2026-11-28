import { Redirect, useLocalSearchParams } from "expo-router";

import { AppText } from "@/components/AppText";
import { Screen } from "@/components/Screen";
import { ANGLES_COPY } from "@/files/copy";

/** `/files/angles/{mapId}` — one «الخيوط» map in full (web
 *  app/files/angles/[mapId]/page.tsx). PLACEHOLDER (plan 10 P0): WP-C replaces
 *  the body with the map view. */
export default function AngleMapRoute() {
  const { mapId } = useLocalSearchParams<{ mapId: string }>();
  if (typeof mapId !== "string" || !mapId) return <Redirect href="/" />;
  return (
    <Screen scroll={false} centred>
      <AppText variant="lg" weight={600} align="center">
        {ANGLES_COPY.viewAngles}
      </AppText>
    </Screen>
  );
}
