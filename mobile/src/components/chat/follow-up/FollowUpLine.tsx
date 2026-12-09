import { memo } from "react";
import { Pressable, StyleSheet } from "react-native";

import { FOLLOW_UP_COPY } from "@contracts";

import { AppText } from "@/components/AppText";
import { Icon } from "@/components/Icon";
import { useTheme } from "@/theme/ThemeProvider";

// The line under a reply that asked «أسئلة المتابعة» (plan §15, D23): it
// reopens that reply's open + pending questions in the sheet. Shown while any
// of them is still unanswered; inert while the conversation is answering (the
// sheet's one message cannot leave then either).

export const FollowUpLine = memo(function FollowUpLine({ disabled, onPress }: { disabled: boolean; onPress: () => void }) {
  const { colours } = useTheme();
  return (
    <Pressable
      testID="follow-up-line"
      accessibilityRole="button"
      accessibilityLabel={FOLLOW_UP_COPY.line}
      accessibilityState={{ disabled }}
      disabled={disabled}
      onPress={onPress}
      style={({ pressed }) => [styles.line, { opacity: disabled ? 0.5 : pressed ? 0.6 : 1 }]}
    >
      <Icon name="question" size={16} colour={colours.primary} />
      <AppText variant="sm" weight={600} tone="link" style={styles.text}>
        {FOLLOW_UP_COPY.line}
      </AppText>
      {/* Points left = «forward» in this RTL-only app (Icon.tsx). */}
      <Icon name="chevronForward" size={13} colour={colours.textMuted} />
    </Pressable>
  );
});

const styles = StyleSheet.create({
  // 44 = a full touch target for one line of text.
  line: { flexDirection: "row", alignItems: "center", alignSelf: "flex-start", gap: 6, minHeight: 44, marginTop: 6, maxWidth: "100%" },
  text: { flexShrink: 1 },
});
