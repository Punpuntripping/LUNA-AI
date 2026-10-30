import { Stack, useLocalSearchParams } from "expo-router";

import { PaywallView } from "@/components/paywall/PaywallView";
import { PAYWALL_COPY, parsePaywallReason } from "@/purchases/catalog";

// «الباقات والأسعار» — in-app purchases (plan 08 §4.1 P3). Opened only through
// `openPaywall(reason)` (src/purchases/open-paywall.ts). The header comes from
// the (app) stack's StackHeader; this screen turns it on itself. `reason` says
// which entry point opened it — the app has no analytics sink, so it only
// changes copy for `basic_ended` (the web's «انتهى اشتراكك في الباقة …» line).
export default function PaywallScreen() {
  const params = useLocalSearchParams<{ reason?: string }>();
  return (
    <>
      <Stack.Screen options={{ headerShown: true, title: PAYWALL_COPY.title }} />
      <PaywallView reason={parsePaywallReason(params.reason)} />
    </>
  );
}
