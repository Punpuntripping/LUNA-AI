import { LEGAL_ROUTES } from "@contracts";
import * as WebBrowser from "expo-web-browser";
import { StyleSheet, View } from "react-native";

import { AppText } from "@/components/AppText";
import { Button } from "@/components/Button";
import { ErrorBanner } from "@/components/ErrorBanner";
import { LinkText } from "@/components/LinkText";
import { WEB_URL } from "@/config/env";
import { PAYWALL_COPY } from "@/purchases/catalog";

import type { CardFeedback } from "./PlanCard";

/** Terms pages in the in-app browser. They are terms, not checkout (plan 07 P6). */
export function openLegalPage(path: string): void {
  WebBrowser.openBrowserAsync(`${WEB_URL}${path}`).catch(() => undefined);
}

/** «الشروط» · «الخصوصية» · «شروط العروض». */
export function LegalLinks() {
  return (
    <View style={styles.links}>
      <LinkText label={PAYWALL_COPY.terms} variant="xs" onPress={() => openLegalPage(LEGAL_ROUTES.terms)} testID="paywall-terms" />
      <AppText variant="xs" tone="subtle">
        ·
      </AppText>
      <LinkText
        label={PAYWALL_COPY.privacy}
        variant="xs"
        onPress={() => openLegalPage(LEGAL_ROUTES.privacy)}
        testID="paywall-privacy"
      />
      <AppText variant="xs" tone="subtle">
        ·
      </AppText>
      <LinkText
        label={PAYWALL_COPY.offerTerms}
        variant="xs"
        onPress={() => openLegalPage(LEGAL_ROUTES.promoTerms)}
        testID="paywall-promo-terms"
      />
    </View>
  );
}

export interface PaywallFooterProps {
  allSar: boolean;
  restoring: boolean;
  locked: boolean;
  feedback: CardFeedback | null;
  onRestore: () => void;
  onManage: () => void;
}

/**
 * Under the cards: the web's points line, then what Apple / Google require
 * on a sign-up screen — restore, the system subscriptions screen, terms and
 * privacy. No web checkout, price or Moyasar mention anywhere (rule 8).
 */
export function PaywallFooter({ allSar, restoring, locked, feedback, onRestore, onManage }: PaywallFooterProps) {
  return (
    <View style={styles.wrap}>
      <AppText variant="xs" tone="muted" align="center">
        {allSar ? `${PAYWALL_COPY.pointsNote} ${PAYWALL_COPY.sarNote}` : PAYWALL_COPY.pointsNote}
      </AppText>
      <Button
        label={PAYWALL_COPY.restore}
        variant="secondary"
        loading={restoring}
        disabled={locked && !restoring}
        onPress={onRestore}
        testID="paywall-restore"
      />
      <ErrorBanner message={feedback?.text ?? null} tone={feedback?.tone ?? "error"} />
      <Button label={PAYWALL_COPY.manage} variant="ghost" disabled={locked} onPress={onManage} testID="paywall-manage" />
      <LegalLinks />
    </View>
  );
}

const styles = StyleSheet.create({
  wrap: { gap: 10, marginTop: 8 },
  links: { flexDirection: "row", flexWrap: "wrap", alignItems: "center", justifyContent: "center", columnGap: 8 },
});
