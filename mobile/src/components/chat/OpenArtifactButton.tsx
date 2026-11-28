import { memo, useState } from "react";
import { Platform, Pressable, StyleSheet, View } from "react-native";

import type { ArtifactInfoMap } from "@/chat/use-workspace-lookup";
import { ActionSheet } from "@/components/ActionSheet";
import { AppText } from "@/components/AppText";
import { Icon } from "@/components/Icon";
import { WiBadge } from "@/components/workspace/WiBadge";
import { definiteArtifactName, wiAlias } from "@/components/workspace/workspace-model";
import { useTheme } from "@/theme/ThemeProvider";

// «افتح ال…» under an answer — reopens an agent output in the ArtifactSheet
// (port of the web ArtifactChip, MessageBubble.tsx). The ids are the turn's own
// outputs, then the earlier ones the reply leans on (`openArtifactIds`). One
// output → the button names it, with its «WI-n» alias in dimmed text (the alias
// the reply may cite); several → «افتح المصادر (n)» opens a picker whose rows
// end in their WI badge. Only kinds the sheet can show (agent_search /
// agent_writing).
//
// Too wide for the row (large font, narrow phone): the name wraps inside the
// button, the alias keeps its full width — never «WI-».

// The picker's Modal must finish dismissing before the ArtifactSheet Modal
// presents (iOS refuses a second modal mid-dismiss).
const PICKER_DISMISS_MS = 350;

const VIEWABLE = new Set(["agent_search", "agent_writing"]);

/** Web `font-mono` for the alias (system monospace). */
const MONO = Platform.select({ ios: "Menlo", default: "monospace" });

/** The ids the sheet can show, in the given order. */
export function viewableArtifacts(ids: readonly string[] | null | undefined, info: ArtifactInfoMap): string[] {
  return (ids ?? []).filter((id) => VIEWABLE.has(info.get(id)?.kind ?? ""));
}

export const OpenArtifactButton = memo(function OpenArtifactButton({
  messageId,
  ids,
  info,
  onOpen,
}: {
  /** The answer this button sits under — keys the picker's open state. */
  messageId: string;
  ids: string[];
  info: ArtifactInfoMap;
  onOpen: (itemId: string) => void;
}) {
  const { colours, radius } = useTheme();
  // Keyed by message id, not a boolean: FlashList recycles this component for
  // other rows, and an open picker must not follow the cell to another answer.
  const [pickerFor, setPickerFor] = useState<string | null>(null);
  if (ids.length === 0) return null;

  const single = ids.length === 1;
  const alias = single ? wiAlias(info.get(ids[0])?.wiSeq) : null;
  const label = single ? `افتح ${definiteArtifactName(info.get(ids[0]))}` : `افتح المصادر (${ids.length})`;

  return (
    <View style={styles.wrap}>
      <Pressable
        testID="open-artifact"
        accessibilityRole="button"
        accessibilityLabel={alias ? `${label} ${alias}` : label}
        onPress={() => (single ? onOpen(ids[0]) : setPickerFor(messageId))}
        style={({ pressed }) => [
          styles.button,
          {
            backgroundColor: colours.primary,
            borderRadius: radius.default,
            opacity: pressed ? 0.85 : 1,
          },
        ]}
      >
        <Icon name="open" size={16} colour={colours.primaryFg} />
        <AppText variant="sm" weight={600} style={[styles.label, { color: colours.primaryFg }]}>
          {label}
        </AppText>
        {/* Plain dimmed text, not a WiBadge: inside the solid CTA a bordered
            pill would read as a second button (web). */}
        {alias ? (
          <AppText variant="xs" style={[styles.alias, { color: colours.primaryFg }]}>
            {alias}
          </AppText>
        ) : null}
      </Pressable>
      {single ? null : (
        <ActionSheet
          visible={pickerFor === messageId}
          onClose={() => setPickerFor(null)}
          title="افتح المصادر"
          actions={ids.map((id) => {
            const entry = info.get(id);
            const rowLabel = entry?.title || definiteArtifactName(entry);
            const rowAlias = wiAlias(entry?.wiSeq);
            return {
              key: id,
              label: rowAlias ? `${rowLabel} ${rowAlias}` : rowLabel,
              icon: "deepSearch",
              // What tells «WI-2» from «WI-3» before opening either (web).
              trailing: <WiBadge seq={entry?.wiSeq} />,
              onPress: () => setTimeout(() => onOpen(id), PICKER_DISMISS_MS),
            };
          })}
          testID="open-artifact-picker"
        />
      )}
    </View>
  );
});

const styles = StyleSheet.create({
  wrap: { flexDirection: "row", marginTop: 12 },
  // flexShrink: never wider than the answer — the name wraps instead (web
  // `h-8` never needs to at its sizes; the paddingVertical only shows then).
  button: {
    flexDirection: "row",
    alignItems: "center",
    flexShrink: 1,
    gap: 6,
    minHeight: 40,
    paddingHorizontal: 14,
    paddingVertical: 4,
  },
  label: { flexShrink: 1 },
  // dir="ltr" font-mono text-xs opacity-70; its own width, never squeezed.
  alias: { flexShrink: 0, fontFamily: MONO, writingDirection: "ltr", opacity: 0.7 },
});
