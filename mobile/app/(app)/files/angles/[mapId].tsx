import { Redirect, useLocalSearchParams } from "expo-router";

import { AngleMapScreen } from "@/components/files/angles/AngleMapScreen";

/** `/files/angles/{mapId}` — one «الخيوط» map in full (web
 *  app/files/angles/[mapId]/page.tsx). The stack header «الخيوط» comes from
 *  `(app)/_layout.tsx`. */
export default function AngleMapRoute() {
  const { mapId } = useLocalSearchParams<{ mapId: string }>();
  if (typeof mapId !== "string" || !mapId) return <Redirect href="/" />;
  return <AngleMapScreen key={mapId} mapId={mapId} />;
}
