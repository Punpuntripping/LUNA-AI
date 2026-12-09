import { memo } from "react";
import { Pressable, StyleSheet } from "react-native";

import { FOLLOW_UP_COPY } from "@contracts";

import { AppText } from "@/components/AppText";
import { Icon } from "@/components/Icon";
import { useTheme } from "@/theme/ThemeProvider";

// «الأسئلة المعلقة (n)» just above the composer (plan §15, D28): the questions
// the user skipped, or left when they typed something else. Opens the same
// sheet. Hidden at 0; inert while the conversation is answering.

export const PendingQuestionsPill = memo(function PendingQuestionsPill({
  count,
  disabled,
  onPress,
}: {
  count: number;
  disabled: boolean;
  onPress: () => void;
}) {
  const { colours, radius } = useTheme();
  if (count <= 0) return null;
  const label = FOLLOW_UP_COPY.pendingPill(count);
  return (
    <Pressable
      testID="follow-up-pending-pill"
      accessibilityRole="button"
      accessibilityLabel={label}
      accessibilityState={{ disabled }}
      disabled={disabled}
      hitSlop={6}
      onPress={onPress}
      style={({ pressed }) => [
        styles.pill,
        {
          borderColor: colours.border,
          borderRadius: radius.full,
          backgroundColor: pressed ? colours.surface2 : colours.surface1,
          opacity: disabled ? 0.5 : 1,
        },
      ]}
    >
      <Icon name="question" size={15} colour={colours.primary} />
      {/* Keyed by its text: Android can keep a stale width for a shrink-wrapped
          Naskh label when only the count changes (Button.tsx, QA F1). */}
      <AppText key={label} variant="sm" weight={600} tone="secondary">
        {label}
      </AppText>
    </Pressable>
  );
});

const styles = StyleSheet.create({
  pill: {
    flexDirection: "row",
    alignItems: "center",
    alignSelf: "flex-start",
    gap: 6,
    minHeight: 36,
    paddingHorizontal: 12,
    marginBottom: 8,
    borderWidth: 1,
  },
});
