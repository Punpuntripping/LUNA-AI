import { Fragment, useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import { AccessibilityInfo, StyleSheet, View, useWindowDimensions } from "react-native";
import Animated, { cubicBezier, useReducedMotion } from "react-native-reanimated";

import {
  CELL_PADDING_X,
  NOTE_TITLE,
  PHRASE_ROTATION_MS,
  TICK_MS,
  formatStageElapsed,
  stageRows,
  tightCells,
  type CellMeasure,
  type StageCell,
} from "@/chat/stage-card";
import { AppText, type AppTextProps } from "@/components/AppText";
import { Icon } from "@/components/Icon";
import { withAlpha } from "@/theme/alpha";
import { codeFontFamilyFor } from "@/theme/fonts";
import { useTheme } from "@/theme/ThemeProvider";
import { MAX_FONT_SCALE, leading, typeVariants } from "@/theme/typography";

import { PushReadyChip } from "./PushReadyChip";

// ─────────────────────────────────────────────────────────────────────────────
// The live stage card shared by DeepSearchProgress («بحث عميق» / «بحث شامل»)
// and FilesProgress («تجهيز المستندات») — port of the web's StageCard.tsx: one
// header line — «title › detail▍ … extras · mm:ss» — then the stages on a
// 6-column grid (a cell spans 2 columns → three per row, or 3 → two per row).
// Each cell is its own progress bar; the caller decides status + fill
// (src/chat/stage-card.ts and the callers' pure modules), this file only draws.
// ─────────────────────────────────────────────────────────────────────────────

/**
 * Local clock: `Date.now()` every TICK_MS while `running`. Drives the timer and
 * the bars' creep without a store write per tick (which would re-render every
 * stream-store consumer for the whole run). Starts on the mount time; the
 * first tick lands within TICK_MS (every reader clamps at 0).
 */
export function useNow(running: boolean): number {
  const [nowMs, setNowMs] = useState(() => Date.now());
  useEffect(() => {
    if (!running) return;
    const id = setInterval(() => setNowMs(Date.now()), TICK_MS);
    return () => clearInterval(id);
  }, [running]);
  return nowMs;
}

/**
 * Index into a rotating phrase list, reset to 0 whenever `resetKey` changes so
 * a fresh stage starts on its first phrase.
 */
export function usePhraseIndex(resetKey: string | null, count: number): number {
  const [index, setIndex] = useState(0);
  // Reset while rendering (React's "adjust state when a prop changes"), so the
  // new stage never paints with the old stage's index.
  const [shownKey, setShownKey] = useState(resetKey);
  if (shownKey !== resetKey) {
    setShownKey(resetKey);
    setIndex(0);
  }
  useEffect(() => {
    if (resetKey === null || count < 2) return;
    const id = setInterval(() => setIndex((i) => (i + 1) % count), PHRASE_ROTATION_MS);
    return () => clearInterval(id);
  }, [resetKey, count]);
  return shownKey === resetKey ? index : 0;
}

/** AppText in the web's `font-code` (Kawkab Mono) — the stage cards' and the
 *  summary chip's "system voice". Answers stay in Naskh. */
export function CodeText({ weight = 400, style, ...rest }: AppTextProps) {
  return <AppText weight={weight} style={[{ fontFamily: codeFontFamilyFor[weight] }, style]} {...rest} />;
}

/** One count in the header before the timer («اكتمل 1 من 4», «42 مصدرًا»).
 *  `strong` = foreground colour; `shrink` = may truncate (the timer never does). */
export function StageExtra({ children, strong, shrink }: { children: string; strong?: boolean; shrink?: boolean }) {
  return (
    <CodeText
      variant="xs"
      tone={strong ? "primary" : "muted"}
      numberOfLines={1}
      style={[styles.line, shrink ? styles.shrink : styles.noShrink]}
    >
      {children}
    </CodeText>
  );
}

/**
 * The expectation-setting note above a long-running card («بحث عميق»,
 * «بحث شامل», «تجهيز المستندات»): this wait is long *by design*, and leaving
 * the app is safe. Static copy — it never reacts to progress.
 *
 * While the run is in flight it also carries the push opt-in (PushReadyChip):
 * the note already says «you can leave», the chip is how they get called back.
 * It owns its own state and renders nothing when push can't help.
 */
export function StageNote({ running, body }: { running: boolean; body: string }) {
  const { colours, radius } = useTheme();
  return (
    <View
      style={[
        styles.note,
        {
          borderColor: withAlpha(colours.primary, 0.3),
          backgroundColor: withAlpha(colours.primary, 0.05),
          borderRadius: radius["2xl"],
        },
      ]}
      testID="stage-note"
    >
      <Icon name="info" size={14} colour={colours.primary} style={styles.noteIcon} />
      <View style={styles.flex}>
        <AppText variant="xs" weight={600}>
          {NOTE_TITLE}
        </AppText>
        <AppText variant="xs" tone="muted" style={styles.noteBody}>
          {body}
        </AppText>
        {running ? <PushReadyChip /> : null}
      </View>
    </View>
  );
}

// ── Motion (Reanimated CSS animations; all off under «تقليل الحركة») ─────────

/** Each new header phrase eases in (web `ds-fade-in`, 300ms ease-standard). */
const FADE_IN = {
  from: { opacity: 0, transform: [{ translateY: 2 }] },
  to: { opacity: 1, transform: [{ translateY: 0 }] },
};
const EASE_STANDARD = cubicBezier(0.4, 0, 0.2, 1);

/** The caret: on for half a second, off for half (web `blink 1s step-end`). */
const BLINK = {
  0: { opacity: 1 },
  0.499: { opacity: 1 },
  0.5: { opacity: 0 },
  0.999: { opacity: 0 },
  1: { opacity: 1 },
};

/** A glossy band sweeping the active fill right → left, the Arabic reading
 *  direction (web `ds-bar-sweep`: translateX is physical, unaffected by RTL). */
const SWEEP = {
  from: { transform: [{ translateX: "100%" as const }] },
  to: { transform: [{ translateX: "-100%" as const }] },
};

/** Dashes of the seam between two stages that run together (`border-dashed`). */
const SEAM_DASHES = [0, 1, 2] as const;

/** Last full-or-one-word decision per cell set: a new card starts on it
 *  instead of flashing full names for the frame before its cells are measured. */
const lastTight = new Map<string, boolean>();

/**
 * Full names when every one fits, otherwise ALL cells one word each. Each cell
 * reports its width (`onLayout`) and a hidden full-name probe reports the
 * label's natural width — neither depends on which label shows, so no flip-flop
 * (rule: `tightCells`). Re-checked whenever a layout changes (rotation, font
 * scale).
 */
function useTightCells(cells: readonly StageCell[]) {
  const signature = cells.map((c) => `${c.key}:${c.span}:${c.label}`).join("|");
  const [measures, setMeasures] = useState<Record<string, CellMeasure>>({});
  const measured = tightCells(
    cells.map((c) => c.key),
    measures,
  );
  useEffect(() => {
    if (measured !== null) lastTight.set(signature, measured);
  }, [signature, measured]);
  const report = useCallback((key: string, part: keyof CellMeasure, width: number) => {
    setMeasures((prev) => (prev[key]?.[part] === width ? prev : { ...prev, [key]: { ...prev[key], [part]: width } }));
  }, []);
  return { tight: measured ?? lastTight.get(signature) ?? false, report };
}

interface StageCardProps {
  /** First word of the header line («بحث عميق»…). */
  title: string;
  /** Live detail after the title (a rotating phrase, a backend label…). */
  detail: string;
  /** False once the run is over: no blinking caret, not busy. */
  running: boolean;
  /** Counts before the timer (`StageExtra`s). */
  extras?: ReactNode;
  elapsedMs: number;
  /** The ONLY announced text: the active stage's name (or the done line). */
  liveLabel: string;
  cells: readonly StageCell[];
}

export function StageCard({ title, detail, running, extras, elapsedMs, liveLabel, cells }: StageCardProps) {
  const { colours, radius, shadows } = useTheme();
  const reduceMotion = useReducedMotion();
  const { fontScale } = useWindowDimensions();
  const { tight, report } = useTightCells(cells);

  // Screen readers hear stage TRANSITIONS only (the web's polite live region
  // holding just this label) — never the timer, never the rotating phrases.
  const announced = useRef(liveLabel);
  useEffect(() => {
    if (announced.current === liveLabel) return;
    announced.current = liveLabel;
    AccessibilityInfo.announceForAccessibility(liveLabel);
  }, [liveLabel]);

  // The caret is 1.05em × 0.5em of the header text.
  const em = typeVariants.xs.fontSize * Math.min(fontScale, MAX_FONT_SCALE);

  return (
    <View style={[styles.shadow, { borderRadius: radius.xl, boxShadow: shadows.shadowSm }]}>
      <View
        accessibilityState={{ busy: running }}
        style={[
          styles.card,
          { borderColor: colours.border, backgroundColor: colours.surface1, borderRadius: radius.xl },
        ]}
        testID="stage-card"
      >
        {/* Header line: title › live detail + caret … extras · timer. */}
        <View style={styles.header}>
          <CodeText variant="xs" weight={700} numberOfLines={1} style={[styles.line, styles.noShrink]}>
            {title}
          </CodeText>
          <CodeText
            variant="xs"
            tone="subtle"
            style={[styles.line, styles.noShrink]}
            accessibilityElementsHidden
            importantForAccessibility="no-hide-descendants"
          >
            ›
          </CodeText>
          <View style={styles.detail} accessibilityElementsHidden importantForAccessibility="no-hide-descendants">
            {/* Keyed by the text: each new phrase remounts and fades in. As wide
                as its own text, so the caret always sits right after it. */}
            <Animated.View
              key={detail}
              style={[
                styles.shrink,
                reduceMotion
                  ? null
                  : {
                      animationName: FADE_IN,
                      animationDuration: 300,
                      animationTimingFunction: EASE_STANDARD,
                      animationFillMode: "both",
                    },
              ]}
            >
              <CodeText variant="xs" tone="muted" numberOfLines={1} style={styles.line}>
                {detail}
              </CodeText>
            </Animated.View>
            {running ? (
              <Animated.View
                style={[
                  { width: em * 0.5, height: em * 1.05, backgroundColor: colours.primary },
                  reduceMotion
                    ? null
                    : {
                        animationName: BLINK,
                        animationDuration: 1000,
                        animationIterationCount: "infinite",
                        animationTimingFunction: "linear",
                      },
                ]}
              />
            ) : null}
          </View>
          {/* The counts may shrink (each truncates); the timer never does. */}
          <View style={styles.extras}>
            {extras}
            <CodeText variant="xs" tone="muted" style={[styles.line, styles.noShrink, styles.tabular]}>
              {formatStageElapsed(elapsedMs)}
            </CodeText>
          </View>
        </View>

        {/* Stages: rows of the 6-column grid; 1px dividers in the border colour,
            a dashed seam where two stages run together. */}
        <View style={[styles.grid, { borderTopColor: colours.border }]}>
          {stageRows(cells).map((row, r) => (
            <View
              key={row[0].key}
              style={[styles.row, r > 0 ? { borderTopWidth: 1, borderTopColor: colours.border } : null]}
            >
              {row.map((cell, i) => (
                <Fragment key={cell.key}>
                  {i > 0 ? <Divider seam={cell.seamBefore === true} /> : null}
                  <Cell cell={cell} short={tight} reduceMotion={reduceMotion} onWidth={report} />
                </Fragment>
              ))}
            </View>
          ))}
        </View>

        {/* Hidden full-name copies (bold, like an active cell) the one-word
            decision measures — laid out unconstrained so each reports its
            natural width. */}
        <View
          pointerEvents="none"
          accessibilityElementsHidden
          importantForAccessibility="no-hide-descendants"
          style={styles.probes}
        >
          {cells.map((cell) => (
            <CodeText
              key={cell.key}
              variant="xs"
              weight={700}
              numberOfLines={1}
              style={styles.line}
              onLayout={(e) => report(cell.key, "probe", e.nativeEvent.layout.width)}
            >
              {cell.label}
            </CodeText>
          ))}
        </View>
      </View>
    </View>
  );
}

function Divider({ seam }: { seam: boolean }) {
  const { colours } = useTheme();
  if (!seam) return <View style={[styles.divider, { backgroundColor: colours.border }]} />;
  return (
    <View style={[styles.divider, styles.seam, { backgroundColor: colours.surface1 }]}>
      {SEAM_DASHES.map((d) => (
        <View key={d} style={[styles.dash, { backgroundColor: colours.borderStrong }]} />
      ))}
    </View>
  );
}

interface CellProps {
  cell: StageCell;
  /** One-word mode (every cell, or none). */
  short: boolean;
  reduceMotion: boolean;
  onWidth: (key: string, part: keyof CellMeasure, width: number) => void;
}

function Cell({ cell, short, reduceMotion, onWidth }: CellProps) {
  const { colours } = useTheme();
  const active = cell.status === "active";
  const fg = colours.primaryFg;
  return (
    <View
      onLayout={(e) => onWidth(cell.key, "cell", e.nativeEvent.layout.width)}
      style={[styles.cell, { flexGrow: cell.span, backgroundColor: colours.surface1 }]}
    >
      {/* The bar — the cell itself. RTL: the fill grows from the start (right)
          edge. LINEAR transition matched to the tick so creep updates read as
          one smooth sweep. */}
      <Animated.View
        pointerEvents="none"
        style={[
          styles.fill,
          { width: `${cell.fill}%`, backgroundColor: withAlpha(colours.primary, 0.15) },
          reduceMotion
            ? null
            : { transitionProperty: "width", transitionDuration: 300, transitionTimingFunction: "linear" },
        ]}
      >
        {active ? (
          <>
            {reduceMotion ? null : (
              <Animated.View
                style={[
                  styles.inset,
                  {
                    experimental_backgroundImage: `linear-gradient(to right, ${withAlpha(fg, 0)}, ${fg}, ${withAlpha(fg, 0)})`,
                    opacity: 0.3,
                    animationName: SWEEP,
                    animationDuration: 2000,
                    animationIterationCount: "infinite",
                    animationTimingFunction: "ease-in-out",
                  },
                ]}
              />
            )}
            <View style={[styles.edge, { backgroundColor: colours.primary }]} />
          </>
        ) : null}
      </Animated.View>

      <CodeText
        variant="xs"
        weight={active ? 700 : 400}
        tone={active ? "primary" : cell.status === "done" ? "secondary" : "subtle"}
        numberOfLines={1}
        accessibilityLabel={cell.label}
        style={[styles.line, styles.shrink]}
      >
        {short ? cell.short : cell.label}
      </CodeText>

      {/* One-word mode drops the ✓ — a finished cell's bar is already full,
          and the room goes to the label. */}
      {cell.status === "done" && !short ? <Icon name="check" size={12} colour={colours.primary} /> : null}
    </View>
  );
}

const styles = StyleSheet.create({
  flex: { flex: 1 },
  shrink: { flexShrink: 1, minWidth: 0 },
  noShrink: { flexShrink: 0 },
  tabular: { fontVariant: ["tabular-nums"] },
  /** `leading-5` over the xs tier. */
  line: { lineHeight: leading[5] },
  note: { flexDirection: "row", alignItems: "flex-start", gap: 8, paddingHorizontal: 16, paddingVertical: 12, borderWidth: 1 },
  noteIcon: { marginTop: 2 },
  noteBody: { marginTop: 4, lineHeight: leading[5] },
  shadow: { alignSelf: "stretch" },
  card: { overflow: "hidden", borderWidth: 1 },
  header: { flexDirection: "row", alignItems: "center", gap: 8, paddingHorizontal: 12, paddingVertical: 4 },
  detail: { flex: 1, minWidth: 0, flexDirection: "row", alignItems: "center", gap: 2 },
  extras: { flexDirection: "row", alignItems: "center", gap: 8, flexShrink: 1, minWidth: 0 },
  grid: { borderTopWidth: 1 },
  row: { flexDirection: "row" },
  divider: { width: 1, alignSelf: "stretch" },
  seam: { paddingVertical: 6, alignItems: "center", justifyContent: "space-between" },
  dash: { width: 1, height: 3 },
  cell: {
    flexBasis: 0,
    minWidth: 0,
    minHeight: 28,
    flexDirection: "row",
    alignItems: "center",
    gap: 6,
    paddingHorizontal: CELL_PADDING_X,
    paddingVertical: 2,
    overflow: "hidden",
  },
  fill: { position: "absolute", top: 0, bottom: 0, start: 0, overflow: "hidden" },
  inset: { position: "absolute", top: 0, bottom: 0, start: 0, end: 0 },
  edge: { position: "absolute", top: 0, bottom: 0, end: 0, width: 2 },
  probes: { position: "absolute", top: 0, start: 0, width: 1000, opacity: 0, alignItems: "flex-start" },
});
