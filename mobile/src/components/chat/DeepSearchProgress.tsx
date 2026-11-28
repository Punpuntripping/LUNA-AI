import { memo, useEffect, useState } from "react";
import { Pressable, ScrollView, StyleSheet, View, useWindowDimensions } from "react-native";
import Animated, { useReducedMotion } from "react-native-reanimated";

import type { SearchStep } from "@contracts";

import {
  DEEP_NOTE_BODY,
  DEEP_TITLE,
  EXTENDED_NOTE_BODY,
  EXTENDED_TITLE,
  SOURCE_FORMS,
  deepSearchCardState,
  deepSearchCells,
  deepSearchDetail,
  deepSearchExtras,
  deepSearchLiveLabel,
  deepSearchPhrases,
  markStepStart,
  type DeepSearchSummary,
} from "@/chat/deep-search-progress";
import { formatStageElapsed } from "@/chat/stage-card";
import { useDeepSearchProgress } from "@/chat/stream-store";
import { Icon } from "@/components/Icon";
import { formatCount } from "@/lib/format";
import { withAlpha } from "@/theme/alpha";
import { useTheme } from "@/theme/ThemeProvider";
import { leading } from "@/theme/typography";

import { CodeText, StageCard, StageExtra, StageNote, useNow, usePhraseIndex } from "./StageCard";
import { TypingIndicator } from "./TypingIndicator";

/**
 * Live step-tracker for a running `deep_search` turn (port of the web's
 * DeepSearchProgress.tsx), shown in place of the typing indicator. «بحث شامل»
 * when the events carry `data.searches` (3 + 3 cells, «دمج المصادر» derived by
 * `isMerging`); «بحث عميق» otherwise (3 + 2). Driven exclusively by real
 * pipeline events: a cell only reaches 100% when the pipeline has actually
 * moved past it. Copy + rules: src/chat/deep-search-progress.ts.
 *
 * Render isolation: this is the ONLY subscriber of the progress slice. Keep it
 * that way — the message list must not re-render on progress events. The
 * timer likewise ticks on local state, never the store.
 */
export const DeepSearchProgress = memo(function DeepSearchProgress({ conversationId }: { conversationId: string }) {
  const progress = useDeepSearchProgress(conversationId);
  const { width } = useWindowDimensions();
  const card = progress ? deepSearchCardState(progress) : null;
  const startedAt = progress?.startedAt ?? null;
  const isDone = card?.isDone ?? false;
  const activeKey = card?.activeKey ?? null;

  const nowMs = useNow(startedAt !== null && !isDone);
  const elapsedMs = startedAt !== null ? Math.max(0, nowMs - startedAt) : 0;

  // When each step was first seen — the origin of that step's creep. Reset on a
  // fresh run.
  const [stepStarts, setStepStarts] = useState<Partial<Record<SearchStep, number>>>({});
  useEffect(() => {
    setStepStarts({});
  }, [startedAt]);
  useEffect(() => {
    setStepStarts((prev) => markStepStart(prev, activeKey, Date.now()));
  }, [activeKey, startedAt]);

  const phrases = card ? deepSearchPhrases(card) : undefined;
  const phraseIndex = usePhraseIndex(activeKey, phrases?.length ?? 0);

  // A deep_search run whose backend never emitted `agent_progress` (deploy
  // skew, resume leg without the hook) degrades to the generic indicator
  // rather than an empty shell. The note still belongs here: that degraded run
  // is just as long.
  if (!progress || !card) {
    return (
      <View style={styles.wrap} testID="deep-search-progress">
        <StageNote running body={DEEP_NOTE_BODY} />
        <TypingIndicator family="deep_search" />
      </View>
    );
  }

  const extras = deepSearchExtras(progress, width);

  return (
    <View style={styles.wrap} testID="deep-search-progress">
      <StageNote running={!isDone} body={card.extended ? EXTENDED_NOTE_BODY : DEEP_NOTE_BODY} />
      <StageCard
        title={card.extended ? EXTENDED_TITLE : DEEP_TITLE}
        detail={deepSearchDetail(progress, card, phraseIndex)}
        running={!isDone}
        elapsedMs={elapsedMs}
        liveLabel={deepSearchLiveLabel(card)}
        cells={deepSearchCells(progress, card, stepStarts, nowMs)}
        extras={
          <>
            {extras.searches ? (
              <StageExtra strong shrink>
                {extras.searches}
              </StageExtra>
            ) : null}
            {extras.sources ? <StageExtra>{extras.sources}</StageExtra> : null}
          </>
        }
      />
    </View>
  );
});

// ─────────────────────────────────────────────────────────────────────────────
// The sealed summary chip — port of the web's DeepSearchSummaryChip.tsx.
// EDITABLE CONFIG — all Arabic copy for the collapsed chip.
// ─────────────────────────────────────────────────────────────────────────────

/** «بحث عميق» — or «بحث شامل» for a run with parallel searches. */
const DEEP_LABEL = "بحث عميق";
const EXTENDED_LABEL = "بحث شامل";

const DEEP_EXPAND_LABEL = "عرض خطوات البحث العميق";
const DEEP_COLLAPSE_LABEL = "إخفاء خطوات البحث العميق";
const EXTENDED_EXPAND_LABEL = "عرض خطوات البحث الشامل";
const EXTENDED_COLLAPSE_LABEL = "إخفاء خطوات البحث الشامل";
const EMPTY_LOG = "لا توجد تفاصيل إضافية";

/** Separator between the chip's parts: «بحث عميق · 24 مصدرًا · 01:50». */
const SEP = "·";

/**
 * Collapsed, session-only receipt of a finished `deep_search` run — what the
 * live tracker becomes once the answer lands. Rendered directly above the
 * assistant message whose id the summary is keyed by; a tap expands the full
 * stage + status log the run produced. Nothing here is persisted: a reload
 * simply drops the chip, the answer stays.
 */
export const DeepSearchSummaryChip = memo(function DeepSearchSummaryChip({ summary }: { summary: DeepSearchSummary }) {
  const { colours, radius } = useTheme();
  const reduceMotion = useReducedMotion();
  const [isOpen, setIsOpen] = useState(false);

  const ext = summary.extended;
  const parts: string[] = [ext ? EXTENDED_LABEL : DEEP_LABEL];
  if (summary.sources > 0) parts.push(formatCount(summary.sources, SOURCE_FORMS));
  parts.push(formatStageElapsed(summary.elapsedMs));

  return (
    // Same alignment as the assistant message it captions (RTL start = right).
    <View style={styles.summary} testID="deep-search-summary">
      <View style={styles.summaryInner}>
        {/* Fixed-height row: exactly as tall as the collapsed chip. */}
        <View style={styles.chipRow}>
          <Pressable
            accessibilityRole="button"
            accessibilityState={{ expanded: isOpen }}
            accessibilityLabel={
              isOpen
                ? ext
                  ? EXTENDED_COLLAPSE_LABEL
                  : DEEP_COLLAPSE_LABEL
                : ext
                  ? EXTENDED_EXPAND_LABEL
                  : DEEP_EXPAND_LABEL
            }
            onPress={() => setIsOpen((open) => !open)}
            style={({ pressed }) => [
              styles.chip,
              {
                borderColor: colours.border,
                backgroundColor: pressed ? colours.surface2 : withAlpha(colours.surface2, 0.4),
                borderRadius: radius.full,
              },
            ]}
          >
            {({ pressed }) => {
              const fg = pressed ? colours.textPrimary : colours.textMuted;
              return (
                <>
                  {/* Collapsed: the caret points along the RTL reading direction. */}
                  <Animated.View
                    style={[
                      { transform: [{ rotate: isOpen ? "0deg" : "90deg" }] },
                      reduceMotion ? null : { transitionProperty: "transform", transitionDuration: 200 },
                    ]}
                  >
                    <Icon name="chevronDown" size={12} colour={fg} />
                  </Animated.View>
                  <Icon name="search" size={12} colour={fg} />
                  {/* Same Kawkab Mono "system voice" as the live tracker it replaces. */}
                  <CodeText variant="xs" numberOfLines={1} style={[styles.chipText, styles.tabular, { color: fg }]}>
                    {parts.join(` ${SEP} `)}
                  </CodeText>
                </>
              );
            }}
          </Pressable>
        </View>

        {isOpen ? (
          <ScrollView
            nestedScrollEnabled
            style={[styles.log, { borderColor: colours.border, backgroundColor: colours.surface1, borderRadius: radius["2xl"] }]}
            contentContainerStyle={styles.logContent}
          >
            {summary.log.length === 0 ? (
              <CodeText variant="xs" tone="muted" style={styles.logLine}>
                {EMPTY_LOG}
              </CodeText>
            ) : (
              summary.log.map((line, i) => (
                <View key={`${i}-${line}`} style={styles.logItem}>
                  <CodeText
                    variant="xs"
                    style={[styles.logLine, styles.tabular, { color: withAlpha(colours.textMuted, 0.6) }]}
                  >
                    {`${i + 1}.`}
                  </CodeText>
                  <CodeText variant="xs" tone="muted" style={[styles.logLine, styles.flex]}>
                    {line}
                  </CodeText>
                </View>
              ))
            )}
          </ScrollView>
        ) : null}
      </View>
    </View>
  );
});

const styles = StyleSheet.create({
  wrap: { gap: 8, alignSelf: "stretch" },
  flex: { flex: 1, minWidth: 0 },
  tabular: { fontVariant: ["tabular-nums"] },
  summary: { alignSelf: "stretch", flexDirection: "row", marginBottom: 6 },
  summaryInner: { maxWidth: "85%", minWidth: 0 },
  chipRow: { height: 28, flexDirection: "row", alignItems: "center" },
  chip: { height: 28, flexDirection: "row", alignItems: "center", gap: 6, paddingHorizontal: 10, borderWidth: 1, minWidth: 0 },
  chipText: { flexShrink: 1 },
  log: { maxHeight: 256, marginTop: 6, marginBottom: 4, borderWidth: 1 },
  logContent: { gap: 4, paddingHorizontal: 12, paddingVertical: 8 },
  logItem: { flexDirection: "row", gap: 6 },
  /** `leading-4`. */
  logLine: { lineHeight: leading[4] },
});
