import type { SubscriptionState } from "@contracts";
import { Linking, StyleSheet, View } from "react-native";

import { AppText } from "@/components/AppText";
import { Button } from "@/components/Button";
import { useIapEntryVisible } from "@/purchases/entry";
import { openPaywall } from "@/purchases/open-paywall";
import { useTheme } from "@/theme/ThemeProvider";

import { subscriptionView } from "./subscription-model";

/**
 * The running plan as settings «الاشتراك» shows it: plan + end / renewal date
 * (or the cancelled note), the store billing warning, who bills it, and one
 * action — «إدارة الاشتراك» (App Store / Google Play), or «ترقية الباقة» → the
 * paywall when nobody bills a plan and purchase entry points are visible. A web
 * subscriber gets the line and nothing to tap (O5). The app never cancels,
 * reactivates or refunds: the store or the web owns that.
 */
export function SubscriptionDetails({ subscription }: { subscription: SubscriptionState }) {
  const { colours, radius } = useTheme();
  const entryVisible = useIapEntryVisible();
  const view = subscriptionView(subscription);
  const manageUrl = view.manageUrl;

  return (
    <View style={styles.wrap} testID="subscription-details">
      <View style={[styles.card, { backgroundColor: colours.surface1, borderColor: colours.border, borderRadius: radius.xl }]}>
        <AppText variant="base" weight={700} testID="subscription-plan">
          {view.plan}
        </AppText>
        {view.dateLine ? (
          <AppText variant="sm" tone="muted" testID="subscription-date">
            {view.dateLine}
          </AppText>
        ) : null}
        {view.cancelledNote ? (
          <AppText variant="sm" tone="muted" testID="subscription-cancelled-note">
            {view.cancelledNote}
          </AppText>
        ) : null}
      </View>

      {view.billingIssue ? (
        <View
          accessibilityRole="alert"
          style={[styles.warning, { backgroundColor: colours.warningBg, borderRadius: radius.default }]}
          testID="subscription-billing-issue"
        >
          <AppText variant="sm" style={{ color: colours.warningFg }}>
            {view.billingIssue}
          </AppText>
        </View>
      ) : null}

      {view.managedLine ? (
        <AppText variant="sm" tone="secondary" testID="subscription-managed-by">
          {view.managedLine}
        </AppText>
      ) : null}

      {manageUrl ? (
        <Button
          label="إدارة الاشتراك"
          variant="secondary"
          onPress={() => void Linking.openURL(manageUrl).catch(() => undefined)}
          testID="subscription-manage"
        />
      ) : null}

      {view.canUpgrade && entryVisible ? (
        <Button
          label="ترقية الباقة"
          variant="secondary"
          onPress={() => openPaywall("settings")}
          testID="subscription-upgrade-open"
        />
      ) : null}
    </View>
  );
}

const styles = StyleSheet.create({
  wrap: { gap: 12 },
  card: { borderWidth: 1, padding: 16, gap: 6 },
  warning: { paddingHorizontal: 12, paddingVertical: 10 },
});
