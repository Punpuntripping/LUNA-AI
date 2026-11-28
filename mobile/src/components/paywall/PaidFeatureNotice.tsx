import { StyleSheet, View } from "react-native";

import { AppText } from "@/components/AppText";
import { Icon } from "@/components/Icon";
import { PAID_FEATURE_UNBLOCK_LINE, type PaidFeatureCopy } from "@/purchases/paid-features";
import { withAlpha } from "@/theme/alpha";
import { useTheme } from "@/theme/ThemeProvider";

/**
 * The head of the paywall when a paid-only feature opened it — the web's
 * `QuotaUpgradeDialog paidFeature`: the feature's title and lead, then the
 * «الاشتراك يفعّل هذه الميزة فوراً.» line in the primary-tinted box with the
 * bolt (web `Zap`). No free week, no countdown: nothing was spent.
 */
export function PaidFeatureNotice({ copy }: { copy: PaidFeatureCopy }) {
  const { colours, radius } = useTheme();
  return (
    <View style={styles.wrap} testID="paywall-paid-feature">
      <AppText variant="h3" weight={700} accessibilityRole="header">
        {copy.title}
      </AppText>
      <AppText variant="sm" tone="muted">
        {copy.message}
      </AppText>
      <View
        style={[
          styles.unblock,
          {
            borderColor: withAlpha(colours.primary, 0.3),
            backgroundColor: withAlpha(colours.primary, 0.05),
            borderRadius: radius.default,
          },
        ]}
      >
        <Icon name="bolt" size={16} colour={colours.primary} style={styles.bolt} />
        <AppText variant="sm" weight={500} style={styles.fill}>
          {PAID_FEATURE_UNBLOCK_LINE}
        </AppText>
      </View>
    </View>
  );
}

const styles = StyleSheet.create({
  wrap: { gap: 8 },
  // rounded-lg border border-primary/30 bg-primary/5 px-3 py-2.5 gap-2
  unblock: { flexDirection: "row", alignItems: "flex-start", gap: 8, borderWidth: 1, paddingHorizontal: 12, paddingVertical: 10 },
  bolt: { marginTop: 3 },
  // The row's width, not shrink-wrapped (Android Naskh clipping at large font scales).
  fill: { flex: 1 },
});
