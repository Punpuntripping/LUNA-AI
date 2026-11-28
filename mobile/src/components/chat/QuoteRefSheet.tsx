import { useState } from "react";
import { ScrollView, StyleSheet, useWindowDimensions, View } from "react-native";

import type { QuoteRef } from "@contracts";

import { Sheet } from "@/components/ActionSheet";
import { AppText } from "@/components/AppText";
import { withAlpha } from "@/theme/alpha";
import { useTheme } from "@/theme/ThemeProvider";
import { typeVariants } from "@/theme/typography";

// `[n]` in a reply built from a prior report (`metadata.quote_refs`): the quote
// opens in place, word for word, with whose words they are — port of the web's
// QuoteRefMarker popover as a bottom sheet (the phone has no hover anchor).
// Same content and order: the note line, the quote «…», «— source».

export interface QuoteRefSheetProps {
  /** The quote behind the tapped `[n]`; null = closed. */
  quote: QuoteRef | null;
  onClose: () => void;
}

/** Web `max-h-[min(22rem,50vh)]`. */
const MAX_HEIGHT = 352;

export function QuoteRefSheet({ quote, onClose }: QuoteRefSheetProps) {
  const { colours } = useTheme();
  const { height } = useWindowDimensions();
  // Keep the last quote while the sheet slides away (state adjusted during
  // render, as ArtifactSheet does), so it never empties on its way down.
  const [last, setLast] = useState<QuoteRef | null>(quote);
  if (quote !== null && quote !== last) setLast(quote);
  const shown = quote ?? last;

  return (
    <Sheet visible={quote !== null} onClose={onClose} testID="quote-ref-sheet">
      {shown ? (
        <ScrollView style={{ maxHeight: Math.min(MAX_HEIGHT, height * 0.5) }} contentContainerStyle={styles.body}>
          {shown.note ? (
            <AppText variant="xs" weight={500} tone="muted">
              {shown.note}
            </AppText>
          ) : null}
          <View style={[styles.quote, { borderStartColor: withAlpha(colours.primary, 0.5) }]}>
            <AppText variant="sm" selectable style={styles.quoteText}>
              «{shown.text}»
            </AppText>
          </View>
          {shown.source ? (
            <AppText variant="xs" tone="muted" style={styles.source}>
              — {shown.source}
            </AppText>
          ) : null}
        </ScrollView>
      ) : null}
    </Sheet>
  );
}

const styles = StyleSheet.create({
  // The sheet frame already pads 8 at the sides: 8 + 8 = the web's px-4.
  body: { paddingHorizontal: 8, paddingTop: 4, paddingBottom: 12, gap: 8 },
  quote: { borderStartWidth: 2, paddingStart: 12 },
  // Web `leading-[1.9]`.
  quoteText: { lineHeight: Math.round(typeVariants.sm.fontSize * 1.9) },
  // Web `leading-relaxed`.
  source: { lineHeight: Math.round(typeVariants.xs.fontSize * 1.625) },
});
