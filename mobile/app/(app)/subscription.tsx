import { useFocusEffect } from "expo-router";
import { useCallback, useRef } from "react";
import { ActivityIndicator, StyleSheet, View } from "react-native";

import { errorMessage } from "@/api/errors";
import { Button } from "@/components/Button";
import { ErrorBanner } from "@/components/ErrorBanner";
import { Screen } from "@/components/Screen";
import { SubscriptionDetails } from "@/components/subscription/SubscriptionDetails";
import { useSubscription } from "@/components/subscription/use-subscription";
import { useTheme } from "@/theme/ThemeProvider";
import { useSession } from "@/auth/session-store";

// Settings «الاشتراك» (plan 07 P4, plan 08 §4.2): the running plan and who
// bills it. Shown with in-app purchases off too — the plan info stands alone.

const LOAD_ERROR = "تعذّر تحميل الاشتراك. حاول مرة أخرى.";

export default function SubscriptionScreen() {
  const { colours } = useTheme();
  const query = useSubscription();
  const { refetch } = query;

  // Back on this screen (e.g. from the paywall) → read the plan again. The
  // first focus is the mount, which already fetches.
  const mounted = useRef(false);
  useFocusEffect(
    useCallback(() => {
      if (mounted.current) {
        void refetch();
        // The plans screen may have changed the plan: /me's paid flags follow
        // (they key the references cache and the paid-only locks).
        useSession.getState().refreshUser().catch(() => undefined);
      }
      mounted.current = true;
    }, [refetch]),
  );

  if (query.isPending) {
    return (
      <Screen centred scroll={false}>
        <ActivityIndicator color={colours.primary} />
      </Screen>
    );
  }

  if (!query.data) {
    return (
      <Screen centred scroll={false}>
        <View style={styles.error}>
          <ErrorBanner message={errorMessage(query.error, LOAD_ERROR)} />
          <Button
            label="إعادة المحاولة"
            variant="secondary"
            loading={query.isFetching}
            onPress={() => void refetch()}
            testID="subscription-retry"
          />
        </View>
      </Screen>
    );
  }

  return (
    <Screen>
      {query.isError ? <ErrorBanner tone="info" message="تعذّر التحديث — تُعرض آخر نسخة محفوظة" /> : null}
      <SubscriptionDetails subscription={query.data} />
    </Screen>
  );
}

const styles = StyleSheet.create({
  error: { gap: 12 },
});
