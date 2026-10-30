import { StyleSheet, View } from "react-native";

import { AppText } from "@/components/AppText";
import type { CardPrice } from "@/purchases/paywall-model";

/**
 * The web's `PlanPrice` (components/pricing/PlanPrice.tsx): the billed amount
 * as ONE large figure, the currency beside it, the regular amount struck
 * through as a smaller SIBLING (never part of the number), then the cadence.
 * Apple 3.1.2: the amount billed is the most prominent price on the card.
 * Wraps at large font scales instead of clipping.
 */
export function PlanPrice({ price, testID }: { price: CardPrice; testID?: string }) {
  return (
    <View style={styles.row} testID={testID}>
      <AppText variant="h1" weight={700} testID={testID ? `${testID}-amount` : undefined}>
        {price.amount}
      </AppText>
      <AppText variant="base" weight={600} style={styles.trailing}>
        {price.currency}
      </AppText>
      {price.regularAmount ? (
        // «بدلاً من» is read aloud but not drawn — the strikethrough says it on screen.
        <AppText
          variant="base"
          tone="muted"
          accessibilityLabel={`بدلاً من ${price.regularAmount}`}
          style={[styles.trailing, styles.struck]}
          testID={testID ? `${testID}-regular` : undefined}
        >
          {price.regularAmount}
        </AppText>
      ) : null}
      <AppText variant="sm" tone="muted" style={styles.trailing}>
        {price.cadence}
      </AppText>
    </View>
  );
}

const styles = StyleSheet.create({
  row: { flexDirection: "row", flexWrap: "wrap", alignItems: "flex-end", columnGap: 6, rowGap: 2 },
  trailing: { paddingBottom: 6 },
  struck: { textDecorationLine: "line-through" },
});
