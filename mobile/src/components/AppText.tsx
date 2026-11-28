import { Dimensions, StyleSheet, Text, type TextProps } from "react-native";

import { useReadingTextStyle } from "@/components/reading/ReadingText";
import { createFontScaleStore, useFontScale } from "@/theme/font-scale";
import { fontFamilyFor, type FontWeight } from "@/theme/fonts";
import { useTheme } from "@/theme/ThemeProvider";
import { MAX_FONT_SCALE, typeVariants, type TypeVariant } from "@/theme/typography";

export type TextTone = "primary" | "secondary" | "muted" | "subtle" | "destructive" | "onPrimary" | "link";

export interface AppTextProps extends TextProps {
  variant?: TypeVariant;
  weight?: FontWeight;
  tone?: TextTone;
  align?: "auto" | "center";
}

/** The OS font scale — one Dimensions listener for every AppText. */
const fontScaleStore = createFontScaleStore({
  read: () => Dimensions.get("window").fontScale,
  listen: (onChange) => {
    const subscription = Dimensions.addEventListener("change", onChange);
    return () => subscription.remove();
  },
});

/** The only Text the app renders: Noto Naskh Arabic, theme colours, RTL base
 *  direction. Alignment stays `auto` — the paragraph's direction decides, so
 *  Arabic sits at the start (right) without ever writing `right`. */
export function AppText({
  variant = "base",
  weight = 400,
  tone = "primary",
  align = "auto",
  style,
  maxFontSizeMultiplier = MAX_FONT_SCALE,
  ...rest
}: AppTextProps) {
  const { colours } = useTheme();
  // Keyed by the OS font scale: a font-size change while the app is open
  // leaves mounted text measured at the old scale (theme/font-scale.ts) — a
  // new Text is measured at the new one.
  const fontScale = useFontScale(fontScaleStore);
  const colour = {
    primary: colours.textPrimary,
    secondary: colours.textSecondary,
    muted: colours.textMuted,
    subtle: colours.textSubtle,
    destructive: colours.destructive,
    onPrimary: colours.primaryFg,
    link: colours.primary,
  }[tone];

  // Inside a reading surface the reader's «إعدادات الخط» resize the variant
  // (size, leading) and may justify paragraphs; a caller's `style` still wins.
  const reading = useReadingTextStyle();
  const base = typeVariants[variant];
  const type = reading
    ? {
        fontSize: Math.round(base.fontSize * reading.scale),
        lineHeight: Math.round(base.lineHeight * reading.scale * reading.leading),
      }
    : base;
  const textAlign = reading?.justify && align === "auto" ? "justify" : align;

  return (
    <Text
      key={fontScale}
      maxFontSizeMultiplier={maxFontSizeMultiplier}
      style={[
        styles.base,
        type,
        { fontFamily: fontFamilyFor[weight], color: colour, textAlign },
        style,
      ]}
      {...rest}
    />
  );
}

const styles = StyleSheet.create({
  base: { writingDirection: "rtl" },
});
