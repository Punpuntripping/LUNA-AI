import { useQuery } from "@tanstack/react-query";
import { useMemo, useState, type ReactNode } from "react";
import { Pressable, StyleSheet, View } from "react-native";

import {
  EXTENDED_ANGLE_STATE_LABELS,
  EXTENDED_SYNTHESIS_AR,
  extendedAngleTitle,
  extendedBoard,
  extendedConfidenceAr,
  extendedMetaPartsAr,
  extendedReportByNumber,
  extendedReportLabelAr,
  extendedReportSideAr,
  extendedReportTitle,
  type ExtendedAngleState,
  type ExtendedBoardRow,
  type ExtendedReport,
  type ExtendedSynthesis,
} from "@contracts";

import { listConversationWorkspace } from "@/api/workspace";
import { workspaceKeys } from "@/chat/keys";
import { AppText } from "@/components/AppText";
import { Icon } from "@/components/Icon";
import { useTheme } from "@/theme/ThemeProvider";

import {
  angleDetails,
  angleGroupColours,
  angleTags,
  boardCountLabel,
  childReportTarget,
  hasTrail,
  knownItemIds,
  presentStates,
  STATE_STYLE,
  type AngleGroupKey,
} from "./extended-synthesis-model";

/**
 * «بحث شامل» — the merged answer's own sections around the ordinary
 * `agent_search` body (port of the web's ExtendedSynthesisSections.tsx, phone
 * layout: one column).
 *
 * - `ExtendedSynthesisLead` — above the answer: the «بحث شامل» chip and the
 *   meta line, «نقاط القوة والضعف» (tally bar, legend, the two groups of
 *   angle cards — a card with an analysis unfolds on tap), then «الجواب».
 * - `ExtendedSynthesisTrail` — below it: «ما حُسم بين البحوث», «ما لم يُحسم
 *   بعد», «أوجه لم تُبحث», «البحوث التي بُني عليها». A report card (and a
 *   «بحث n» chip) opens that child item (`onOpenReport`); one known to be gone
 *   is not offered.
 */

// ---------------------------------------------------------------------------
// Above the answer
// ---------------------------------------------------------------------------

export function ExtendedSynthesisLead({
  data,
  refCount,
}: {
  data: ExtendedSynthesis;
  /** The item's reference count (the loaded list, else `metadata.ref_count`). */
  refCount: number | null;
}) {
  const { colours } = useTheme();
  const meta = extendedMetaPartsAr(data, refCount);
  return (
    <View testID="extended-synthesis-lead">
      <View style={[styles.header, { borderBottomColor: colours.border }]}>
        <View style={styles.wrapRow}>
          <Capsule label={EXTENDED_SYNTHESIS_AR.chip} bg={colours.primary} fg={colours.primaryFg} weight={600} />
        </View>
        {meta.length > 0 ? (
          <View style={styles.metaRow}>
            {meta.map((part) => (
              <AppText key={part} variant="sm" tone="muted">
                {part}
              </AppText>
            ))}
          </View>
        ) : null}
      </View>
      <Scoreboard data={data} />
      <AppText variant="lg" weight={700} accessibilityRole="header" style={styles.answerHeading}>
        {EXTENDED_SYNTHESIS_AR.answer}
      </AppText>
    </View>
  );
}

function Scoreboard({ data }: { data: ExtendedSynthesis }) {
  const { colours } = useTheme();
  const board = useMemo(() => extendedBoard(data), [data]);
  if (board.rows.length === 0) return null;
  const present = presentStates(board.counts);
  return (
    <Block title={EXTENDED_SYNTHESIS_AR.board} count={boardCountLabel(board.rows.length)} edge="bottom">
      <View
        accessible
        accessibilityRole="image"
        accessibilityLabel={EXTENDED_SYNTHESIS_AR.boardAria}
        style={[styles.tally, { backgroundColor: colours.surface3 }]}
      >
        {present.map((k) => (
          <View key={k} style={{ flex: board.counts[k], backgroundColor: colours[STATE_STYLE[k].bar] }} />
        ))}
      </View>
      <View style={styles.legend}>
        {present.map((k) => (
          <View key={k} style={styles.legendItem}>
            <View style={[styles.swatch, { backgroundColor: colours[STATE_STYLE[k].bar] }]} />
            <AppText variant="xs" tone="secondary">
              {`${EXTENDED_ANGLE_STATE_LABELS[k]} ${board.counts[k]}`}
            </AppText>
          </View>
        ))}
      </View>
      <View style={styles.groups}>
        <AngleGroup group="mine" title={EXTENDED_SYNTHESIS_AR.mine} rows={board.mine} clientSide={data.client_side} />
        <AngleGroup group="theirs" title={EXTENDED_SYNTHESIS_AR.theirs} rows={board.theirs} clientSide={data.client_side} />
      </View>
    </Block>
  );
}

/** «نقاط قوتك» / «نقاط الخصم وما يجب الرد عليه»: a tinted panel, an icon and
 *  a heading in the group's ink, then its cards (web `AngleGroup`). */
function AngleGroup({
  group,
  title,
  rows,
  clientSide,
}: {
  group: AngleGroupKey;
  title: string;
  rows: ExtendedBoardRow[];
  clientSide: string;
}) {
  const { colours, scheme, radius } = useTheme();
  const look = angleGroupColours(colours, scheme, group);
  return (
    <View
      style={[styles.group, { backgroundColor: look.panelBg, borderColor: look.panelBorder, borderRadius: radius.xl }]}
      testID={`extended-group-${group}`}
    >
      <View style={styles.groupHead} accessible accessibilityRole="header" accessibilityLabel={`${title} ${rows.length}`}>
        <View style={[styles.groupIcon, { backgroundColor: look.iconBg }]}>
          <Icon name={group === "mine" ? "shieldCheck" : "shieldAlert"} size={14} colour={look.iconFg} />
        </View>
        <AppText variant="base" weight={700} style={[styles.shrink, { color: look.title }]}>
          {title}
        </AppText>
        <AppText variant="sm" tone="muted">
          {String(rows.length)}
        </AppText>
      </View>
      {rows.length > 0 ? (
        rows.map((row) => <AngleCard key={row.angle.id} row={row} clientSide={clientSide} />)
      ) : (
        <AppText variant="xs" tone="muted">
          {EXTENDED_SYNTHESIS_AR.none}
        </AppText>
      )}
    </View>
  );
}

function AngleCard({ row, clientSide }: { row: ExtendedBoardRow; clientSide: string }) {
  const { colours, radius } = useTheme();
  // Web `<details>`: closed until tapped.
  const [open, setOpen] = useState(false);
  const { angle, status, note } = row;
  const tags = angleTags(angle, clientSide);
  const details = angleDetails(angle);
  const frame = { borderColor: colours.border, backgroundColor: colours.surface1, borderRadius: radius.default };

  const summary = (
    <>
      <View style={styles.angleHead}>
        <StatePill state={status} label={EXTENDED_ANGLE_STATE_LABELS[status]} />
        <AppText variant="base" weight={600} style={styles.flex}>
          {angle.title}
        </AppText>
      </View>
      {note ? (
        <AppText variant="sm" tone="secondary">
          {note}
        </AppText>
      ) : null}
      {tags.length > 0 ? (
        <View style={styles.wrapRow}>
          {tags.map((t) => (
            <Tag key={t.text} text={t.text} strong={t.strong} />
          ))}
        </View>
      ) : null}
    </>
  );

  // An angle the metadata does not describe has nothing to unfold.
  if (details.length === 0) return <View style={[styles.card, styles.cardPad, frame]}>{summary}</View>;
  return (
    <View style={[styles.card, frame]}>
      <Pressable
        accessibilityRole="button"
        accessibilityState={{ expanded: open }}
        onPress={() => setOpen((v) => !v)}
        style={({ pressed }) => [styles.cardPad, styles.summary, pressed && { opacity: 0.75 }]}
      >
        {summary}
      </Pressable>
      {open ? (
        <View style={styles.details}>
          <DashedRule colour={colours.border} />
          <View style={styles.detailsBody}>
            <AppText variant="xs" tone="subtle">
              {EXTENDED_SYNTHESIS_AR.analysis}
            </AppText>
            {details.map(([label, text]) => (
              <AppText key={label} variant="sm" tone="secondary">
                <AppText variant="sm" weight={600} tone="primary">
                  {label}:
                </AppText>{" "}
                {text}
              </AppText>
            ))}
          </View>
        </View>
      ) : null}
    </View>
  );
}

// ---------------------------------------------------------------------------
// Below the answer
// ---------------------------------------------------------------------------

/** Which child items still exist: the conversation's list (the chat lookup's
 *  cache entry). `null` while it loads or when it is truncated → trust the id. */
function useKnownItems(conversationId: string | null): Set<string> | null {
  const { data } = useQuery({
    queryKey: workspaceKeys.byConversation(conversationId ?? ""),
    queryFn: () => listConversationWorkspace(conversationId as string),
    enabled: !!conversationId,
    staleTime: 30_000,
  });
  return useMemo(() => knownItemIds(data), [data]);
}

export function ExtendedSynthesisTrail({
  data,
  conversationId,
  onOpenReport,
}: {
  data: ExtendedSynthesis;
  conversationId: string | null;
  /** Open a child report (its own `agent_search` item). */
  onOpenReport: (itemId: string) => void;
}) {
  const { colours, radius } = useTheme();
  const known = useKnownItems(conversationId);
  const opener = (report: ExtendedReport | undefined) => {
    const id = childReportTarget(conversationId, report, known);
    return id ? () => onOpenReport(id) : undefined;
  };

  if (!hasTrail(data)) return null;
  const box = [styles.box, { borderColor: colours.border, borderRadius: radius.default }];
  return (
    <View style={styles.trail} testID="extended-synthesis-trail">
      {data.resolved.length > 0 ? (
        <Block title={EXTENDED_SYNTHESIS_AR.resolved} count={data.resolved.length} edge="top">
          {data.resolved.map((r, i) => (
            <View key={`${i}-${r.topic}`} style={box}>
              <View style={styles.resolvedHead}>
                <AppText variant="base" weight={700} style={styles.topic}>
                  {r.topic}
                </AppText>
                <StatePill
                  state={r.settled ? "supported" : "open"}
                  label={r.settled ? EXTENDED_SYNTHESIS_AR.settled : EXTENDED_SYNTHESIS_AR.unsettled}
                />
              </View>
              {r.decision ? (
                <AppText variant="sm" tone="secondary">
                  {r.decision}
                </AppText>
              ) : null}
              {r.reports.length > 0 ? (
                <View style={styles.wrapRow}>
                  {r.reports.map((n) => {
                    const report = extendedReportByNumber(data, n);
                    return (
                      <ReportLink
                        key={n}
                        label={extendedReportLabelAr(n)}
                        title={report ? extendedReportTitle(report) : undefined}
                        onOpen={opener(report)}
                      />
                    );
                  })}
                </View>
              ) : null}
            </View>
          ))}
        </Block>
      ) : null}

      {data.gaps.length > 0 ? (
        <Block title={EXTENDED_SYNTHESIS_AR.gaps} count={data.gaps.length} edge="top">
          {data.gaps.map((g, i) => (
            <View key={`${i}-${g}`} style={styles.bulletRow}>
              <View style={[styles.bullet, { backgroundColor: colours.textSubtle }]} />
              <AppText variant="sm" tone="secondary" style={styles.flex}>
                {g}
              </AppText>
            </View>
          ))}
        </Block>
      ) : null}

      {data.left_out.length > 0 ? (
        <Block title={EXTENDED_SYNTHESIS_AR.leftOut} count={data.left_out.length} edge="top">
          {data.left_out.map((x, i) => (
            <View key={`${i}-${x.angle}`} style={box}>
              <AppText variant="base" weight={700}>
                {x.title || x.angle}
              </AppText>
              {x.why ? (
                <AppText variant="sm" tone="secondary">
                  {x.why}
                </AppText>
              ) : null}
            </View>
          ))}
        </Block>
      ) : null}

      {data.reports.length > 0 ? (
        <Block title={EXTENDED_SYNTHESIS_AR.reports} count={data.reports.length} edge="top">
          <View style={styles.reports}>
            {data.reports.map((r) => (
              <ReportCard key={r.n} data={data} report={r} onOpen={opener(r)} />
            ))}
          </View>
        </Block>
      ) : null}
    </View>
  );
}

function ReportLink({ label, title, onOpen }: { label: string; title?: string; onOpen?: () => void }) {
  const { colours } = useTheme();
  const look = [styles.reportLink, { borderColor: colours.border, backgroundColor: colours.surface2 }];
  const text = (
    <AppText variant="xs" style={styles.reportLinkText}>
      {label}
    </AppText>
  );
  if (!onOpen) {
    return (
      <View style={look} accessible accessibilityLabel={label} accessibilityHint={title}>
        {text}
      </View>
    );
  }
  return (
    <Pressable
      accessibilityRole="button"
      accessibilityLabel={label}
      accessibilityHint={title}
      onPress={onOpen}
      hitSlop={10}
      style={({ pressed }) => [look, pressed && { backgroundColor: colours.surface3, borderColor: colours.borderStrong }]}
    >
      {text}
    </Pressable>
  );
}

function ReportCard({ data, report, onOpen }: { data: ExtendedSynthesis; report: ExtendedReport; onOpen?: () => void }) {
  const { colours, radius } = useTheme();
  const side = extendedReportSideAr(report.mode);
  const confidence = extendedConfidenceAr(report.confidence);
  const body = (
    <>
      <View style={styles.wrapRow}>
        {side ? <Capsule label={side} bg={colours.pillBg} fg={colours.pillFg} /> : null}
        {report.ok ? (
          confidence ? (
            <Capsule label={confidence} bg={colours.pillBg} fg={colours.pillFg} />
          ) : null
        ) : (
          <StatePill state="not_researched" label={EXTENDED_SYNTHESIS_AR.incomplete} />
        )}
      </View>
      <AppText variant="base" weight={600}>
        {extendedReportTitle(report)}
      </AppText>
      {report.angles.length > 0 ? (
        <View style={styles.wrapRow}>
          {report.angles.map((id) => (
            <Tag key={id} text={extendedAngleTitle(data, id)} />
          ))}
        </View>
      ) : null}
      {onOpen ? (
        <AppText variant="xs" weight={600} tone="link">
          {EXTENDED_SYNTHESIS_AR.openReport}
        </AppText>
      ) : null}
    </>
  );
  const frame = { borderColor: colours.border, backgroundColor: colours.surface2, borderRadius: radius.xl };
  if (!onOpen) return <View style={[styles.reportCard, frame]}>{body}</View>;
  return (
    <Pressable
      accessibilityRole="button"
      onPress={onOpen}
      style={({ pressed }) => [styles.reportCard, frame, pressed && { borderColor: colours.borderStrong }]}
      testID={`extended-report-${report.n}`}
    >
      {body}
    </Pressable>
  );
}

// ---------------------------------------------------------------------------

function Block({
  title,
  count,
  edge,
  children,
}: {
  title: string;
  count?: string | number;
  /** The web block's `border-t` / `border-b`. */
  edge: "top" | "bottom";
  children: ReactNode;
}) {
  const { colours } = useTheme();
  const rule =
    edge === "top"
      ? { borderTopWidth: StyleSheet.hairlineWidth, borderTopColor: colours.border }
      : { borderBottomWidth: StyleSheet.hairlineWidth, borderBottomColor: colours.border };
  return (
    <View style={[styles.block, rule]}>
      <View style={styles.blockHead}>
        <AppText variant="lg" weight={700} accessibilityRole="header" style={styles.shrink}>
          {title}
        </AppText>
        {count !== undefined ? (
          <AppText variant="sm" tone="muted">
            {String(count)}
          </AppText>
        ) : null}
      </View>
      {children}
    </View>
  );
}

/** Web `PILL`: a scoreboard state's colours. */
function StatePill({ state, label }: { state: ExtendedAngleState; label: string }) {
  const { colours } = useTheme();
  const s = STATE_STYLE[state];
  return <Capsule label={label} bg={colours[s.pillBg]} fg={colours[s.pillFg]} weight={600} />;
}

/** Web `CHIP` / `PILL`: a rounded-full label that never wraps. */
function Capsule({ label, bg, fg, weight = 400 }: { label: string; bg: string; fg: string; weight?: 400 | 600 }) {
  return (
    <View style={[styles.capsule, { backgroundColor: bg }]}>
      <AppText variant="xs" weight={weight} numberOfLines={1} style={{ color: fg }}>
        {label}
      </AppText>
    </View>
  );
}

/** Web `TAG`: outlined, muted; `strong` = «لصالح الخصم…». */
function Tag({ text, strong = false }: { text: string; strong?: boolean }) {
  const { colours } = useTheme();
  return (
    <View style={[styles.tag, { borderColor: strong ? colours.borderStrong : colours.border }]}>
      <AppText variant="xs" style={{ color: strong ? colours.textSecondary : colours.textMuted }}>
        {text}
      </AppText>
    </View>
  );
}

/** A dashed hairline (web `border-dashed`): RN draws a dashed border only on
 *  all four sides, so a 1dp window onto a dashed box's top edge. */
function DashedRule({ colour }: { colour: string }) {
  return (
    <View style={styles.dashClip}>
      <View style={[styles.dash, { borderColor: colour }]} />
    </View>
  );
}

const styles = StyleSheet.create({
  flex: { flex: 1 },
  shrink: { flexShrink: 1 },
  wrapRow: { flexDirection: "row", flexWrap: "wrap", alignItems: "center", gap: 6 },
  header: { gap: 8, paddingBottom: 16, borderBottomWidth: StyleSheet.hairlineWidth },
  metaRow: { flexDirection: "row", flexWrap: "wrap", columnGap: 14, rowGap: 4 },
  answerHeading: { paddingTop: 20, paddingBottom: 12 },
  block: { gap: 12, paddingVertical: 20 },
  blockHead: { flexDirection: "row", alignItems: "center", gap: 8 },
  tally: { flexDirection: "row", height: 8, borderRadius: 999, overflow: "hidden" },
  legend: { flexDirection: "row", flexWrap: "wrap", columnGap: 12, rowGap: 6 },
  legendItem: { flexDirection: "row", alignItems: "center", gap: 4 },
  swatch: { width: 10, height: 10, borderRadius: 3 },
  groups: { gap: 14 },
  group: { gap: 8, borderWidth: 1, padding: 10 },
  groupHead: { flexDirection: "row", alignItems: "center", gap: 8, paddingHorizontal: 2 },
  groupIcon: { width: 24, height: 24, borderRadius: 12, alignItems: "center", justifyContent: "center" },
  card: { borderWidth: StyleSheet.hairlineWidth, overflow: "hidden" },
  cardPad: { paddingHorizontal: 12, paddingVertical: 10 },
  summary: { gap: 4 },
  angleHead: { flexDirection: "row", alignItems: "flex-start", gap: 8 },
  details: { paddingHorizontal: 12, paddingBottom: 12 },
  detailsBody: { gap: 6, paddingTop: 10 },
  dashClip: { height: 1, overflow: "hidden" },
  dash: { height: 2, borderWidth: 1, borderStyle: "dashed", borderRadius: 1 },
  trail: { marginTop: 24 },
  box: { gap: 4, borderWidth: StyleSheet.hairlineWidth, paddingHorizontal: 12, paddingVertical: 10 },
  resolvedHead: { flexDirection: "row", flexWrap: "wrap", alignItems: "flex-start", gap: 8 },
  topic: { flexGrow: 1, flexShrink: 1, minWidth: 120 },
  bulletRow: { flexDirection: "row", alignItems: "flex-start", gap: 8 },
  bullet: { width: 6, height: 6, borderRadius: 3, marginTop: 9 },
  reports: { gap: 10 },
  reportCard: { gap: 8, borderWidth: StyleSheet.hairlineWidth, padding: 12 },
  reportLink: { borderWidth: StyleSheet.hairlineWidth, borderRadius: 999, paddingHorizontal: 8, minHeight: 22, justifyContent: "center" },
  reportLinkText: { lineHeight: 22 },
  capsule: { flexShrink: 0, borderRadius: 999, paddingHorizontal: 10, minHeight: 24, justifyContent: "center" },
  tag: { borderWidth: StyleSheet.hairlineWidth, borderRadius: 999, paddingHorizontal: 8, minHeight: 20, justifyContent: "center" },
});
