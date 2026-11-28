import {
  NotoNaskhArabic_400Regular,
  NotoNaskhArabic_500Medium,
  NotoNaskhArabic_600SemiBold,
  NotoNaskhArabic_700Bold,
} from "@expo-google-fonts/noto-naskh-arabic";

// Same family as the web (frontend/app/layout.tsx: Noto Naskh Arabic 400–700).
// Loaded at runtime with useFonts() while the splash screen is held; at the
// first dev build this moves to the expo-font config plugin (embedded fonts).
//
// Plus the web's `font-code` (Kawkab Mono, OFL — licence beside the files): the
// Arabic monospace "system voice" of the live stage cards (StageCard) and the
// deep-search summary chip, nothing else. The .ttf files are the upstream
// v0.501 release the web's woff2 come from (github.com/aiaf/kawkab-mono).

const KawkabMono_400Regular: number = require("../../assets/fonts/kawkab-mono/KawkabMono-Regular.ttf");
const KawkabMono_700Bold: number = require("../../assets/fonts/kawkab-mono/KawkabMono-Bold.ttf");

export const fontMap = {
  NotoNaskhArabic_400Regular,
  NotoNaskhArabic_500Medium,
  NotoNaskhArabic_600SemiBold,
  NotoNaskhArabic_700Bold,
  KawkabMono_400Regular,
  KawkabMono_700Bold,
};

export type FontWeight = 400 | 500 | 600 | 700;

/** Android ignores `fontWeight` on custom fonts — each weight is its own family. */
export const fontFamilyFor: Record<FontWeight, keyof typeof fontMap> = {
  400: "NotoNaskhArabic_400Regular",
  500: "NotoNaskhArabic_500Medium",
  600: "NotoNaskhArabic_600SemiBold",
  700: "NotoNaskhArabic_700Bold",
};

/** `font-code` (Kawkab Mono) per weight. The web ships 400 and 700 only, so the
 *  browser's matching applies: 500 → 400, 600 → 700. */
export const codeFontFamilyFor: Record<FontWeight, keyof typeof fontMap> = {
  400: "KawkabMono_400Regular",
  500: "KawkabMono_400Regular",
  600: "KawkabMono_700Bold",
  700: "KawkabMono_700Bold",
};
