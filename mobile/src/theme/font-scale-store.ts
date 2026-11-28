import { Dimensions } from "react-native";

import { createFontScaleStore, useFontScale } from "./font-scale";

/** The app's one font-scale store (font-scale.ts) — one Dimensions listener
 *  for AppText and every FontScaleBoundary. */
const fontScaleStore = createFontScaleStore({
  read: () => Dimensions.get("window").fontScale,
  listen: (onChange) => {
    const subscription = Dimensions.addEventListener("change", onChange);
    return () => subscription.remove();
  },
});

/** The OS font scale the UI is laid out for: it changes only once a live
 *  font-size change has settled on the native side. Key remounts by it. */
export function useLayoutFontScale(): number {
  return useFontScale(fontScaleStore);
}
