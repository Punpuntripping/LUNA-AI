import { StyleSheet, View } from "react-native";

import { AppText } from "@/components/AppText";
import { Button } from "@/components/Button";
import { ErrorBanner } from "@/components/ErrorBanner";
import { Icon } from "@/components/Icon";
import { PAYWALL_COPY } from "@/purchases/catalog";
import type { PlanCard as PlanCardModel } from "@/purchases/paywall-model";
import { useTheme } from "@/theme/ThemeProvider";

import { PlanPrice } from "./PlanPrice";

export interface CardFeedback {
  tone: "info" | "error";
  text: string;
}

export interface PlanCardProps {
  card: PlanCardModel;
  /** This card's purchase is running (store sheet, then activation). */
  busy: boolean;
  /** Paid — waiting for the plan to show («جارٍ تفعيل اشتراكك…»). */
  activating: boolean;
  /** Another purchase / restore is running. */
  locked: boolean;
  feedback: CardFeedback | null;
  onBuy: () => void;
}

/**
 * One plan, laid out like the web's /pricing card: name, tagline, price, the
 * term / offer note, «المقاعد محدودة», features, then the action. Apple 3.1.2
 * content travels with it: the offer schedule and the auto-renew line with the
 * full renewal price.
 */
export function PlanCard({ card, busy, activating, locked, feedback, onBuy }: PlanCardProps) {
  const { colours, radius } = useTheme();
  const { copy } = card;
  const testID = `paywall-card-${card.planId}`;

  return (
    <View
      testID={testID}
      style={[
        styles.card,
        {
          backgroundColor: colours.surface1,
          borderColor: copy.highlighted ? colours.primary : colours.border,
          borderWidth: copy.highlighted ? 1.5 : 1,
          borderRadius: radius["2xl"],
        },
      ]}
    >
      {copy.highlighted ? (
        <View style={[styles.pill, { backgroundColor: colours.primary, borderRadius: radius.full }]}>
          <AppText variant="xs" weight={600} tone="onPrimary">
            {PAYWALL_COPY.popular}
          </AppText>
        </View>
      ) : null}

      <View style={styles.head}>
        <AppText variant="h3" weight={700}>
          {copy.nameAr}
        </AppText>
        <AppText variant="sm" tone="muted">
          {copy.tagline}
        </AppText>
      </View>

      {card.price ? <PlanPrice price={card.price} testID={`${testID}-price`} /> : null}
      {card.billingNote ? (
        <AppText variant="xs" tone="muted" testID={`${testID}-note`}>
          {card.billingNote}
        </AppText>
      ) : null}
      {card.limitedSeats ? (
        <AppText variant="xs" weight={600} tone="link" testID={`${testID}-seats`}>
          {PAYWALL_COPY.seatsLimited}
        </AppText>
      ) : null}

      <View style={styles.features}>
        {copy.features.map((feature) => (
          <View key={feature} style={styles.feature}>
            <Icon name="check" size={16} colour={colours.primary} style={styles.check} />
            <AppText variant="sm" style={styles.featureText}>
              {feature}
            </AppText>
          </View>
        ))}
      </View>

      {card.schedule ? (
        <AppText variant="sm" weight={600} testID={`${testID}-schedule`}>
          {card.schedule}
        </AppText>
      ) : null}
      {card.renewal ? (
        <AppText variant="xs" tone="secondary" testID={`${testID}-renewal`}>
          {card.renewal}
        </AppText>
      ) : null}

      <View style={styles.action}>
        {card.status === "buy" ? (
          <Button
            label={PAYWALL_COPY.cta}
            variant={copy.highlighted ? "primary" : "secondary"}
            loading={busy}
            disabled={locked && !busy}
            onPress={onBuy}
            testID={`${testID}-buy`}
          />
        ) : null}
        {card.status === "current" ? (
          <View
            style={[styles.current, { backgroundColor: colours.brandSoftBg, borderRadius: radius.default }]}
            testID={`${testID}-current`}
          >
            <AppText variant="sm" weight={600} align="center" style={{ color: colours.brandSoftFg }}>
              {PAYWALL_COPY.current}
            </AppText>
          </View>
        ) : null}
        {card.status === "unavailable" && card.unavailableNote ? (
          <AppText variant="sm" tone="muted" testID={`${testID}-unavailable`}>
            {card.unavailableNote}
          </AppText>
        ) : null}
        {activating ? (
          <AppText variant="sm" tone="muted" align="center" accessibilityLiveRegion="polite">
            {PAYWALL_COPY.activating}
          </AppText>
        ) : null}
        <ErrorBanner message={feedback?.text ?? null} tone={feedback?.tone ?? "error"} />
      </View>
    </View>
  );
}

const styles = StyleSheet.create({
  card: { padding: 20, gap: 8 },
  pill: { alignSelf: "flex-start", paddingHorizontal: 12, paddingVertical: 2 },
  head: { gap: 2 },
  features: { gap: 8, marginTop: 8 },
  feature: { flexDirection: "row", alignItems: "flex-start", gap: 8 },
  check: { marginTop: 4 },
  featureText: { flex: 1 },
  action: { gap: 8, marginTop: 12 },
  current: { minHeight: 48, justifyContent: "center", paddingHorizontal: 16 },
});
