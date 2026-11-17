import { router } from "expo-router";
import { StyleSheet, View } from "react-native";

import { AppText } from "@/components/AppText";
import { IconButton } from "@/components/IconButton";
import { workspaceHref } from "@/components/workspace/hrefs";
import { useWorkspaceCount } from "@/components/workspace/use-workspace";
import { useTheme } from "@/theme/ThemeProvider";

/**
 * The leaf at the end of the chat header (left in RTL): opens «المخرجات» — the
 * conversation's workspace screen — over the whole page. Carries the number of
 * items once known; dimmed on «محادثة جديدة», which has nothing yet.
 */
export function OutputsButton({ conversationId }: { conversationId: string | null }) {
  const { colours } = useTheme();
  const count = useWorkspaceCount(conversationId ?? undefined, conversationId !== null);

  return (
    <View>
      <IconButton
        icon="leaf"
        label="المخرجات"
        value={count ? String(count) : undefined}
        colour={colours.primary}
        disabled={conversationId === null}
        onPress={() => {
          if (conversationId) router.push(workspaceHref(conversationId));
        }}
        testID="chat-outputs"
      />
      {count ? (
        <View
          pointerEvents="none"
          accessibilityElementsHidden
          importantForAccessibility="no-hide-descendants"
          style={[styles.badge, { backgroundColor: colours.primary, borderColor: colours.surface1 }]}
          testID="chat-outputs-badge"
        >
          <AppText weight={700} tone="onPrimary" align="center" maxFontSizeMultiplier={1} style={styles.badgeText}>
            {count > 9 ? "9+" : String(count)}
          </AppText>
        </View>
      ) : null}
    </View>
  );
}

const styles = StyleSheet.create({
  badge: {
    position: "absolute",
    top: 4,
    end: 2,
    minWidth: 18,
    minHeight: 18,
    paddingHorizontal: 4,
    borderRadius: 9,
    borderWidth: 1.5,
    alignItems: "center",
    justifyContent: "center",
  },
  badgeText: { fontSize: 11, lineHeight: 15, includeFontPadding: false, textAlignVertical: "center" },
});
