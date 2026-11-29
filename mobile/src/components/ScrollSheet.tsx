import { useCallback, useState, type ReactNode } from "react";
import {
  ScrollView,
  StyleSheet,
  useWindowDimensions,
  View,
  type LayoutChangeEvent,
  type StyleProp,
  type ViewStyle,
} from "react-native";
import { useSafeAreaInsets } from "react-native-safe-area-context";

import { useTheme } from "@/theme/ThemeProvider";

import { Sheet, SHEET_FRAME } from "./ActionSheet";
import { AppText } from "./AppText";
import { Button } from "./Button";
import { IconButton } from "./IconButton";
import { scrollSheetHeight } from "./scroll-sheet-model";

export type ContentSizeHandler = (width: number, height: number) => void;

export interface ScrollSheetProps {
  visible: boolean;
  onClose: () => void;
  /** Pinned above the scroll, next to «×». */
  title: string;
  testID?: string;
  /** The body, inside the sheet's own ScrollView… */
  children?: ReactNode;
  /** …padded by this (default: the frame's 8 + 8 = the web's px-4). */
  contentContainerStyle?: StyleProp<ViewStyle>;
  /**
   * …or a body that is its own (virtualised) scroller — SourceReader's
   * FlashList. It fills the space between the pinned rows and must hand
   * `onContentSizeChange` to its list, so the sheet can size itself on it.
   * Wins over `children`.
   */
  renderScroller?: (onContentSizeChange: ContentSizeHandler) => ReactNode;
}

/**
 * A popup over a report (owner, 2026-11-29): a reference or an attachment
 * slides up from below and covers 50%–70% of the screen (`scrollSheetHeight`
 * — a short body sits at 50%, a longer one grows to 70% and scrolls). The
 * title and «×» stay pinned above the scroll and a full-width «تراجع» below
 * it; «×», «تراجع», Android's back key and a tap on the backdrop all close it.
 * Nothing underneath moves: the report keeps its scroll.
 *
 * Built on Sheet, so it registers with the modal coordinator (the chat
 * freezes its list while it is up; a host that leaves for another screen
 * waits on `modalCoordinator.whenSettled` after closing it).
 */
export function ScrollSheet({ visible, onClose, testID, ...panel }: ScrollSheetProps) {
  return (
    <Sheet visible={visible} onClose={onClose} testID={testID}>
      {/* Mounted per presentation (the Modal drops its children once hidden):
          every opening measures afresh. */}
      <Panel onClose={onClose} testID={testID} {...panel} />
    </Sheet>
  );
}

function Panel({
  title,
  onClose,
  testID,
  children,
  contentContainerStyle,
  renderScroller,
}: Omit<ScrollSheetProps, "visible">) {
  const { colours } = useTheme();
  const { height: window } = useWindowDimensions();
  const insets = useSafeAreaInsets();
  const [header, setHeader] = useState(0);
  const [footer, setFooter] = useState(0);
  const [content, setContent] = useState(0);
  const height = scrollSheetHeight({ window, frame: SHEET_FRAME + insets.bottom, header, footer, content });

  const onContentSizeChange = useCallback<ContentSizeHandler>((_w, h) => setContent(h), []);
  const onHeaderLayout = useCallback((e: LayoutChangeEvent) => setHeader(e.nativeEvent.layout.height), []);
  const onFooterLayout = useCallback((e: LayoutChangeEvent) => setFooter(e.nativeEvent.layout.height), []);

  return (
    <View style={{ height }}>
      <View style={styles.header} onLayout={onHeaderLayout}>
        {/* flex: 1 — never shrink-wrapped (Naskh clipping at large font scales, QA F3). */}
        <AppText variant="base" weight={600} accessibilityRole="header" style={styles.title}>
          {title}
        </AppText>
        <IconButton
          icon="close"
          label="إغلاق"
          size={18}
          colour={colours.textMuted}
          onPress={onClose}
          testID={testID ? `${testID}-close` : undefined}
        />
      </View>
      <View style={styles.body}>
        {renderScroller ? (
          renderScroller(onContentSizeChange)
        ) : (
          // No flexGrow on the content: its height must not follow the
          // viewport's, or the sheet could never come back down.
          <ScrollView
            style={styles.body}
            contentContainerStyle={contentContainerStyle ?? styles.content}
            onContentSizeChange={onContentSizeChange}
          >
            {children}
          </ScrollView>
        )}
      </View>
      <View style={[styles.footer, { borderTopColor: colours.border }]} onLayout={onFooterLayout}>
        <Button label="تراجع" variant="secondary" onPress={onClose} testID={testID ? `${testID}-back` : undefined} />
      </View>
    </View>
  );
}

const styles = StyleSheet.create({
  header: { flexDirection: "row", alignItems: "flex-start", gap: 4, paddingStart: 8, paddingEnd: 2, paddingTop: 4 },
  // Web `text-base leading-7` (the close glyph's 44 box centres on this line).
  title: { flex: 1, lineHeight: 28, paddingTop: 8 },
  // Between the pinned rows, inside the panel's computed height.
  body: { flex: 1 },
  // The sheet frame already pads 8 at the sides: 8 + 8 = the web's px-4.
  content: { paddingHorizontal: 8, paddingBottom: 12 },
  footer: { paddingHorizontal: 8, paddingTop: 8, borderTopWidth: StyleSheet.hairlineWidth },
});
