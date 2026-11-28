import { LEGAL_ROUTES, type PaywallReason } from "@contracts";
import { useQuery } from "@tanstack/react-query";
import { useLocalSearchParams } from "expo-router";
import { useState } from "react";
import { ActivityIndicator, StyleSheet, View } from "react-native";

import { errorMessage } from "@/api/errors";
import { ActionSheet } from "@/components/ActionSheet";
import { AppText } from "@/components/AppText";
import { Button } from "@/components/Button";
import { ErrorBanner } from "@/components/ErrorBanner";
import { Icon } from "@/components/Icon";
import { LinkText } from "@/components/LinkText";
import { Screen } from "@/components/Screen";
import { modalCoordinator } from "@/lib/modal-coordinator";
import { usePurchasesAvailable } from "@/purchases/availability";
import { PAYWALL_COPY, type PlanId } from "@/purchases/catalog";
import { loadPaywall } from "@/purchases/offers";
import { PAID_FEATURE_COPY, parsePaidFeature } from "@/purchases/paid-features";
import { buildPaywallModel, DISABLED_PAYWALL, endsWebPlanFor, type PlanCard as PlanCardModel } from "@/purchases/paywall-model";
import { buyOffer, openManageSubscriptions, restoreStorePurchases } from "@/purchases/purchase";
import { showToast } from "@/stores/toast";
import { useTheme } from "@/theme/ThemeProvider";

import { PaidFeatureNotice } from "./PaidFeatureNotice";
import { LegalLinks, openLegalPage, PaywallFooter } from "./PaywallFooter";
import { PlanCard, type CardFeedback } from "./PlanCard";

/** Under `["payments"]`: a purchase / restore invalidates it with the subscription. */
export const paywallKeys = { all: ["payments", "paywall"] as const };

type Target = PlanId | "restore";

/**
 * The paywall body (plan 08 §4.1 P3): what `GET /payments/app-offers` allows,
 * priced by the store, in the web's /pricing layout. States: loading · load
 * error · disabled («الاشتراك من التطبيق غير متاح حالياً», no buy buttons) ·
 * billed by the other store · web subscriber (line only, no link — O5) · ready.
 * There is no link or button to web checkout anywhere on it.
 *
 * Opened by a paid-only feature (`reason` `paid_feature` + route param
 * `feature`, see `openPaidFeaturePaywall`): the plans are headed by that
 * feature's copy — the web's `QuotaUpgradeDialog paidFeature`.
 */
export function PaywallView({ reason }: { reason: PaywallReason | null }) {
  const { colours, radius } = useTheme();
  const params = useLocalSearchParams<{ feature?: string }>();
  const paidFeature = reason === "paid_feature" ? parsePaidFeature(params.feature) : null;
  const available = usePurchasesAvailable();
  const [busy, setBusy] = useState<Target | null>(null);
  const [activating, setActivating] = useState<PlanId | null>(null);
  const [feedback, setFeedback] = useState<{ target: Target; value: CardFeedback } | null>(null);
  const [confirm, setConfirm] = useState<PlanCardModel | null>(null);

  const query = useQuery({
    queryKey: [...paywallKeys.all, available],
    queryFn: loadPaywall,
    staleTime: 0,
    // The store sheet backgrounds the app: no refetch under a running purchase.
    refetchOnWindowFocus: busy === null,
  });

  if (query.isPending) {
    return (
      <Screen centred scroll={false}>
        <ActivityIndicator color={colours.primary} testID="paywall-loading" />
      </Screen>
    );
  }

  if (!query.data) {
    return (
      <Screen centred scroll={false}>
        <View style={styles.error}>
          <ErrorBanner message={errorMessage(query.error, PAYWALL_COPY.loadError)} />
          <Button
            label="إعادة المحاولة"
            variant="secondary"
            loading={query.isFetching}
            onPress={() => void query.refetch()}
            testID="paywall-retry"
          />
        </View>
      </Screen>
    );
  }

  const load = query.data;
  const model = load.kind === "loaded" ? buildPaywallModel(load.data) : DISABLED_PAYWALL;
  const locked = busy !== null;
  const feedbackFor = (target: Target) => (feedback?.target === target ? feedback.value : null);

  const buy = async (card: PlanCardModel) => {
    if (load.kind !== "loaded" || !card.offer || busy !== null) return;
    const product = load.data.products.get(card.offer.product_id);
    if (!product) return;
    setBusy(card.planId);
    setFeedback(null);
    const result = await buyOffer({
      store: load.data.store,
      planId: card.planId,
      offer: card.offer,
      product,
      response: load.data.response,
      onPurchased: () => setActivating(card.planId),
    });
    setBusy(null);
    setActivating(null);
    if (result.kind === "cancelled") return;
    if (result.kind === "error") {
      setFeedback({ target: card.planId, value: { tone: "error", text: result.message } });
      return;
    }
    const text = result.kind === "activated" ? PAYWALL_COPY.activated : PAYWALL_COPY.activationPending;
    setFeedback({ target: card.planId, value: { tone: "info", text } });
    if (result.kind === "activated") showToast(text);
  };

  const onBuy = (card: PlanCardModel) => {
    // A running web plan ends with this purchase: say so before the store sheet.
    if (model.endsWebPlan && endsWebPlanFor(card.planId)) setConfirm(card);
    else void buy(card);
  };

  const restore = async () => {
    if (busy !== null) return;
    setBusy("restore");
    setFeedback(null);
    const result = await restoreStorePurchases();
    setBusy(null);
    if (result) setFeedback({ target: "restore", value: { tone: result.tone, text: result.message } });
  };

  const pendingConfirm = confirm;

  return (
    <Screen>
      {reason === "basic_ended" && model.state === "ready" ? (
        <ErrorBanner tone="info" message={PAYWALL_COPY.basicEnded} />
      ) : null}
      {/* Only while something can be sold: «الاشتراك يفعّل هذه الميزة فوراً»
          beside «الاشتراك من التطبيق غير متاح حالياً» would contradict it. */}
      {paidFeature && model.state === "ready" ? <PaidFeatureNotice copy={PAID_FEATURE_COPY[paidFeature]} /> : null}
      {model.managedNotice ? (
        <View style={styles.notice} testID="paywall-managed">
          <ErrorBanner tone="info" message={model.managedNotice} />
        </View>
      ) : null}
      {model.endsWebPlan ? (
        <AppText variant="xs" tone="secondary" testID="paywall-ends-web-plan">
          {PAYWALL_COPY.endsWebPlan}
        </AppText>
      ) : null}
      {model.message ? <ErrorBanner tone="info" message={model.message} /> : null}

      {model.state === "ready" && model.cards.length > 0 ? (
        <View style={styles.header}>
          {/* The only scarcity signal anywhere — no count, batch or date (web /pricing). */}
          {model.campaignVisible ? (
            <View
              style={[
                styles.badge,
                { borderColor: colours.primary, backgroundColor: colours.brandSoftBg, borderRadius: radius.full },
              ]}
              testID="paywall-campaign"
            >
              <Icon name="sparkles" size={14} colour={colours.primary} />
              <AppText variant="xs" weight={600} tone="link">
                {`${PAYWALL_COPY.earlyAdopters} · ${PAYWALL_COPY.seatsLimited}`}
              </AppText>
            </View>
          ) : null}
          {model.campaignVisible ? (
            <LinkText
              label={PAYWALL_COPY.promoTerms}
              variant="xs"
              weight={400}
              onPress={() => openLegalPage(LEGAL_ROUTES.promoTerms)}
              testID="paywall-promo-terms-note"
            />
          ) : null}
          <AppText variant="sm" tone="muted" align="center">
            {PAYWALL_COPY.lead}
          </AppText>
        </View>
      ) : null}

      {model.cards.map((card) => (
        <PlanCard
          key={card.planId}
          card={card}
          busy={busy === card.planId}
          activating={activating === card.planId}
          locked={locked}
          feedback={feedbackFor(card.planId)}
          onBuy={() => onBuy(card)}
        />
      ))}

      {model.state === "ready" ? (
        <PaywallFooter
          allSar={model.allSar}
          restoring={busy === "restore"}
          locked={locked}
          feedback={feedbackFor("restore")}
          onRestore={() => void restore()}
          onManage={() => void openManageSubscriptions()}
        />
      ) : (
        <LegalLinks />
      )}

      <ActionSheet
        visible={pendingConfirm !== null}
        onClose={() => setConfirm(null)}
        title={PAYWALL_COPY.confirmTitle}
        message={PAYWALL_COPY.endsWebPlan}
        actions={[
          {
            key: "buy",
            label: PAYWALL_COPY.confirmAction,
            onPress: () => {
              // The store sheet waits until this sheet has left the screen.
              if (pendingConfirm) modalCoordinator.whenSettled(() => void buy(pendingConfirm));
            },
          },
        ]}
        testID="paywall-confirm"
      />
    </Screen>
  );
}

const styles = StyleSheet.create({
  error: { gap: 12 },
  notice: { gap: 6 },
  header: { alignItems: "center", gap: 4 },
  badge: {
    flexDirection: "row",
    alignItems: "center",
    gap: 6,
    borderWidth: 1,
    paddingHorizontal: 12,
    paddingVertical: 4,
  },
});
