import { useState } from "react";
import { Pressable, StyleSheet, View, type StyleProp, type ViewStyle } from "react-native";

import { plainArticleText, type FilePinnedText } from "@contracts";

import { AppText } from "@/components/AppText";
import { Icon } from "@/components/Icon";
import { FILES_COPY } from "@/files/copy";
import { useTheme } from "@/theme/ThemeProvider";

export interface PinnedTextsProps {
  pins: FilePinnedText[] | undefined;
  /** Called when the list opens — a host inside a ScrollView may scroll the
   *  block into view (the web's `scrollIntoView({ block: "nearest" })`). */
  onExpand?: () => void;
  style?: StyleProp<ViewStyle>;
}

/**
 * «الإحالات (n)» — the official articles a section of the file cites,
 * collapsed by default (port of the web's components/files/PinnedTexts.tsx).
 * The same disclosure as «الإحالات» in an opened reference (`CrossRefs`): a
 * quiet toggle, then one tinted block per article — its title, then its
 * official wording as plain text (`plainArticleText`).
 *
 * Used under a section and under a full-text file (WP-B) and in the «الخيوط»
 * section sheet (WP-C). Renders nothing when there is nothing pinned (the
 * backend sends nothing unless `FILE_PINNED_TEXTS_UI_*` is on for the user).
 */
export function PinnedTexts({ pins, onExpand, style }: PinnedTextsProps) {
  const { colours, radius } = useTheme();
  const [expanded, setExpanded] = useState(false);

  if (!pins || pins.length === 0) return null;

  const toggle = () => {
    if (!expanded) onExpand?.();
    setExpanded(!expanded);
  };

  return (
    <View style={[styles.root, { borderTopColor: colours.border }, style]}>
      <Pressable
        accessibilityRole="button"
        accessibilityState={{ expanded }}
        accessibilityLabel={`${FILES_COPY.pinnedTexts} (${pins.length})`}
        onPress={toggle}
        style={({ pressed }) => [styles.toggle, { opacity: pressed ? 0.6 : 1 }]}
        testID="pinned-texts-toggle"
      >
        <View style={expanded ? styles.chevronOpen : undefined}>
          <Icon name="chevronDown" size={14} colour={colours.textMuted} />
        </View>
        <AppText variant="xs" weight={500} tone="muted">
          {`${FILES_COPY.pinnedTexts} (${pins.length})`}
        </AppText>
      </Pressable>

      {expanded ? (
        <View style={styles.list}>
          {pins.map((pin) => (
            <View
              key={pin.article_id}
              style={[styles.item, { backgroundColor: colours.surface2, borderRadius: radius.default }]}
            >
              <AppText variant="xs" weight={500} selectable>
                {pin.title}
              </AppText>
              <AppText variant="xs" tone="muted" selectable>
                {plainArticleText(pin.text)}
              </AppText>
            </View>
          ))}
        </View>
      ) : null}
    </View>
  );
}

const styles = StyleSheet.create({
  root: { borderTopWidth: StyleSheet.hairlineWidth, marginTop: 12, paddingTop: 4 },
  // 44 pt touch target (the web's max-md:py-2 on the toggle).
  toggle: { minHeight: 44, flexDirection: "row", alignItems: "center", gap: 6 },
  chevronOpen: { transform: [{ rotate: "180deg" }] },
  list: { gap: 10, marginTop: 2 },
  item: { paddingHorizontal: 10, paddingVertical: 8, gap: 2 },
});
