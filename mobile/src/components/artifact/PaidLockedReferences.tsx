import { StyleSheet, View } from "react-native";

import { AppText } from "@/components/AppText";
import { Icon } from "@/components/Icon";
import { openPaidFeaturePaywall } from "@/components/paywall/use-paid-features";
import { useIapEntryVisible } from "@/purchases/entry";
import { PAID_PLANS_CTA, paidLockedReferencesLine } from "@/purchases/paid-features";
import { withAlpha } from "@/theme/alpha";
import { useTheme } from "@/theme/ThemeProvider";

import { ActionChip } from "./ActionChip";

export interface PaidLockedReferencesProps {
  /** `paid_locked_count` — how many sources the server withheld (> 0). */
  count: number;
  /** Runs right before the paywall is pushed — the artifact sheet hides while
   *  another screen is up, so it can save its scroll anchor (as `openSource`). */
  onBeforeOpen?: () => void;
}

/**
 * Paid-only sources (owner 2026-11-25) — the web ReferencePanel's
 * PaidLockedReferences: on a free / marketing_* plan `GET /workspace/{id}/
 * references` answers `{references: [], paid_locked_count}`, and «المراجع»
 * becomes the count, a lock and the line «يستند هذا المستند إلى … . عرض
 * المصادر متاح في الباقات المدفوعة.». «عرض الباقات» opens the plans with the
 * sources copy — only while the app sells (store rules); otherwise the line
 * stands alone.
 *
 * Mount it IN PLACE of the «المراجع» heading + list when
 * `showsPaidLockedReferences(refs.data)` (src/purchases/paid-features.ts);
 * the disclaimer still follows it.
 */
export function PaidLockedReferences({ count, onBeforeOpen }: PaidLockedReferencesProps) {
  const { colours, radius } = useTheme();
  const entryVisible = useIapEntryVisible();
  const openPlans = () => {
    onBeforeOpen?.();
    openPaidFeaturePaywall("sources");
  };
  return (
    <View style={styles.wrap} testID="paid-locked-refs">
      <AppText variant="lg" weight={600} accessibilityRole="header">
        {"المراجع "}
        <AppText variant="lg" weight={600} tone="muted">
          ({count})
        </AppText>
      </AppText>
      <View
        style={[
          styles.box,
          {
            borderColor: colours.border,
            backgroundColor: withAlpha(colours.surface2, 0.4),
            borderRadius: radius.default,
          },
        ]}
      >
        <View style={styles.line}>
          <Icon name="lock" size={16} colour={colours.textMuted} style={styles.lock} />
          <AppText variant="sm" tone="muted" style={styles.fill}>
            {paidLockedReferencesLine(count)}
          </AppText>
        </View>
        {entryVisible ? (
          <View style={styles.action}>
            <ActionChip label={PAID_PLANS_CTA} onPress={openPlans} testID="paid-locked-refs-plans" />
          </View>
        ) : null}
      </View>
    </View>
  );
}

const styles = StyleSheet.create({
  // ArtifactBody's «المراجع» heading spacing (marginTop 12, marginBottom 8).
  wrap: { marginTop: 12, gap: 8, paddingBottom: 12 },
  // rounded-lg border border-dashed bg-muted/40 px-3 py-3 gap-3
  box: { borderWidth: 1, borderStyle: "dashed", paddingHorizontal: 12, paddingVertical: 12, gap: 12 },
  line: { flexDirection: "row", alignItems: "flex-start", gap: 8 },
  lock: { marginTop: 3 },
  // The row's width, not shrink-wrapped (Android Naskh clipping at large font scales).
  fill: { flex: 1 },
  action: { alignSelf: "flex-start" },
});
