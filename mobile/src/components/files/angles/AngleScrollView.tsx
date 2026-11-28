import { createContext, useContext, useMemo, useRef, type ComponentRef, type ReactNode } from "react";
import { ScrollView, StyleSheet, View, type StyleProp, type ViewStyle } from "react-native";

import { revealOffset } from "./angles-model";

export type ViewNode = ComponentRef<typeof View>;

export interface AngleScrollApi {
  /**
   * Scrolls so `node`'s top sits `REVEAL_MARGIN` below the top of the
   * viewport (the web's `scrollIntoView({ block: "start" })` + `scroll-mt-4`).
   * `onlyIfAbove`: only when the node's top has scrolled above the viewport.
   */
  reveal: (node: ViewNode | null | undefined, onlyIfAbove?: boolean) => void;
}

const AngleScrollContext = createContext<AngleScrollApi | null>(null);

/** The enclosing `AngleScrollView`'s api; null outside one (the map then only
 *  highlights — nothing scrolls). */
export function useAngleScroll(): AngleScrollApi | null {
  return useContext(AngleScrollContext);
}

export interface AngleScrollViewProps {
  children: ReactNode;
  /** Padding etc. of the scrolled content (applied to the measured content view). */
  contentStyle?: StyleProp<ViewStyle>;
  testID?: string;
}

/**
 * The vertical scroller of the «الخيوط» screens (the pane's stack, the map
 * page). Cards and the map measure themselves against its content view
 * (`measureLayout`, host refs — New Architecture) and scroll there through
 * `useAngleScroll().reveal`. Fills its parent (`flex: 1`): mount it where a
 * screen's scroll view goes, never inside another vertical ScrollView.
 */
export function AngleScrollView({ children, contentStyle, testID }: AngleScrollViewProps) {
  const scrollRef = useRef<ScrollView>(null);
  const contentRef = useRef<ViewNode>(null);
  const offset = useRef(0);

  const api = useMemo<AngleScrollApi>(
    () => ({
      reveal: (node, onlyIfAbove = false) => {
        const content = contentRef.current;
        if (!node || !content) return;
        node.measureLayout(
          content,
          (_x, y) => {
            const next = revealOffset(y, offset.current, undefined, onlyIfAbove);
            if (next !== null) scrollRef.current?.scrollTo({ y: next, animated: true });
          },
          () => undefined,
        );
      },
    }),
    [],
  );

  return (
    <AngleScrollContext.Provider value={api}>
      <ScrollView
        ref={scrollRef}
        style={styles.root}
        onScroll={(e) => {
          offset.current = e.nativeEvent.contentOffset.y;
        }}
        scrollEventThrottle={32}
        keyboardShouldPersistTaps="handled"
        testID={testID}
      >
        {/* The content's top is the scroll content's 0, so a node measured
            against it is in scroll-offset coordinates. */}
        <View ref={contentRef} collapsable={false} style={contentStyle}>
          {children}
        </View>
      </ScrollView>
    </AngleScrollContext.Provider>
  );
}

const styles = StyleSheet.create({
  root: { flex: 1, direction: "rtl" },
});
