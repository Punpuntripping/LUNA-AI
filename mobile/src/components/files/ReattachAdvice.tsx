import { StyleSheet, View, type StyleProp, type ViewStyle } from "react-native";

import { AppText } from "@/components/AppText";
import { Icon } from "@/components/Icon";
import { FILES_COPY } from "@/files/copy";
import { useTheme } from "@/theme/ThemeProvider";

interface ReattachAdviceProps {
  /** `inline`: a small tag on a card. `banner`: a strip across a viewer. */
  variant?: "inline" | "banner";
  style?: StyleProp<ViewStyle>;
}

/**
 * «ننصح بإعادة إرفاق هذا الملف» — on a file whose stored extraction is known to
 * be shorter than the file (`reattach_advised`, decided on the server). The
 * owner's rule (2026-11-20): advise, give no reason. Port of web
 * ReattachAdvice — deliberately NOT behind the «الملفات» switch: the old
 * attachment view and the workspace card show it too.
 */
export function ReattachAdvice({ variant = "inline", style }: ReattachAdviceProps) {
  const { colours, radius } = useTheme();
  const fg = colours.warningFg;
  if (variant === "banner") {
    return (
      <View
        accessibilityRole="text"
        style={[styles.banner, { backgroundColor: colours.warningBg, borderBottomColor: colours.border }, style]}
        testID="reattach-advice-banner"
      >
        <Icon name="attachFile" size={14} colour={fg} />
        <AppText variant="xs" weight={500} style={[styles.flex, { color: fg }]}>
          {FILES_COPY.reattachAdvised}
        </AppText>
      </View>
    );
  }
  return (
    <View
      accessibilityRole="text"
      style={[styles.inline, { backgroundColor: colours.warningBg, borderRadius: radius.md }, style]}
      testID="reattach-advice"
    >
      <Icon name="attachFile" size={14} colour={fg} />
      <AppText variant="xs" weight={500} numberOfLines={1} style={[styles.shrink, { color: fg }]}>
        {FILES_COPY.reattachAdvised}
      </AppText>
    </View>
  );
}

const styles = StyleSheet.create({
  banner: {
    flexDirection: "row",
    alignItems: "center",
    gap: 8,
    paddingHorizontal: 12,
    paddingVertical: 8,
    borderBottomWidth: StyleSheet.hairlineWidth,
  },
  inline: {
    flexDirection: "row",
    alignItems: "center",
    alignSelf: "flex-start",
    maxWidth: "100%",
    gap: 6,
    paddingHorizontal: 8,
    paddingVertical: 4,
  },
  flex: { flex: 1 },
  shrink: { flexShrink: 1 },
});
