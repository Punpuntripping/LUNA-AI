import { Image, View, type StyleProp, type ViewStyle } from "react-native";

import { useTheme } from "@/theme/ThemeProvider";

// Port of the web `components/brand/BrandLockup.tsx` — the «ريحان» Kufic
// wordmark with the leaf over the ن, swapped by colour scheme. Same files as
// the web's `public/brand/lockup-on-{light,dark}.png`: deep green `#264236`
// ink for light, cream `#FCF8F2` ink for dark, both on transparency, one crop
// box (640×326) — so one aspect ratio serves both.
//
// The lockup IS the brand name: never put a «ريحان» text label next to it.
// Sized by height, like the web (`h-7` sidebar = 28, `h-16` login = 64,
// `h-20` chat hero = 80).

const LIGHT = require("../../assets/brand/lockup-on-light.png");
const DARK = require("../../assets/brand/lockup-on-dark.png");
const RATIO = 640 / 326;

export function BrandLockup({ height, style }: { height: number; style?: StyleProp<ViewStyle> }) {
  const { scheme } = useTheme();
  return (
    <View style={style} accessible accessibilityRole="image" accessibilityLabel="ريحان">
      <Image
        source={scheme === "dark" ? DARK : LIGHT}
        style={{ height, width: Math.round(height * RATIO) }}
        resizeMode="contain"
      />
    </View>
  );
}
