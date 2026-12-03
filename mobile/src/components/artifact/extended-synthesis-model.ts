import {
  ANGLE_KIND_LABELS,
  ANGLE_STRENGTH_LABELS,
  EXTENDED_ANGLE_STATES,
  EXTENDED_SYNTHESIS_AR,
  extendedOpponentTagAr,
  isOpponentAngle,
  type ExtendedAngle,
  type ExtendedAngleState,
  type ExtendedReport,
  type ExtendedSynthesis,
} from "@contracts";

import { withAlpha } from "@/theme/alpha";
import type { ColourScheme } from "@/theme/theme";
import { threadColours } from "@/theme/thread";
import type { ColourName, Colours } from "@/theme/tokens.generated";

// «بحث شامل» (`metadata.subtype = "extended_synthesis"`) — the view rules of
// the web's ExtendedSynthesisSections.tsx / AgentSearchViewer.tsx, pure so they
// are tested. Parsing and the words live in `@contracts` (extended-synthesis.ts).

/** Pill + tally/legend colour per scoreboard state (web `STATE_STYLE`):
 *  «الخيوط»'s two colours (`--thread-*`, light + dark) — mauve for the client
 *  (ثابت, soft: له ردّ), sky against them (في غير صالح الموكّل, soft: مفتوح);
 *  لم يُبحث neutral grey. Never the status traffic light. */
export const STATE_STYLE: Record<ExtendedAngleState, { pillBg: ColourName; pillFg: ColourName; bar: ColourName }> = {
  supported: { pillBg: "threadMauveSolid", pillFg: "threadMauveSolidFg", bar: "threadMauveLine" },
  answered: { pillBg: "threadMauveTint", pillFg: "threadMauveInk", bar: "threadMauveSoftLine" },
  open: { pillBg: "threadSkyTint", pillFg: "threadSkyInk", bar: "threadSkySoftLine" },
  against: { pillBg: "threadSkySolid", pillFg: "threadSkySolidFg", bar: "threadSkyLine" },
  not_researched: { pillBg: "surface3", pillFg: "textMuted", bar: "borderStrong" },
};

export type AngleGroupKey = "mine" | "theirs";

export interface AngleGroupColours {
  panelBg: string;
  panelBorder: string;
  /** The heading's icon disc. */
  iconBg: string;
  iconFg: string;
  /** The heading text. */
  title: string;
}

/** «نقاط قوتك» / «نقاط الخصم وما يجب الرد عليه» — each its own tinted panel,
 *  icon and heading (web `GROUP_STYLE`). The panel's fill is lighter in dark
 *  (web `dark:bg-thread-mauve/25`, `…-sky/25`) so the cards on it stay the
 *  lighter surface. */
export function angleGroupColours(colours: Colours, scheme: ColourScheme, group: AngleGroupKey): AngleGroupColours {
  const t = threadColours(colours, group === "mine" ? "mauve" : "sky");
  return {
    panelBg: withAlpha(t.tint, scheme === "dark" ? 0.25 : 0.45),
    panelBorder: withAlpha(t.line, group === "mine" ? 0.3 : 0.35),
    iconBg: t.solid,
    iconFg: t.solidFg,
    title: t.ink,
  };
}

/** «نقاط القوة والضعف»'s count: «N أوجه». */
export function boardCountLabel(rows: number): string {
  return `${rows} أوجه`;
}

/** The legend's states that occur, in the legend's order. */
export function presentStates(counts: Record<ExtendedAngleState, number>): ExtendedAngleState[] {
  return EXTENDED_ANGLE_STATES.filter((k) => counts[k] > 0);
}

export interface AngleTag {
  text: string;
  /** «لصالح الخصم…» — the stronger border / text. */
  strong: boolean;
}

/** An angle card's tags: kind · «قوة الوجه في الملف: …» · «لصالح الخصم[: party]» · «قد يكون خطأ قراءة». */
export function angleTags(angle: ExtendedAngle, clientSide: string): AngleTag[] {
  const tags: AngleTag[] = [];
  if (angle.kind) tags.push({ text: ANGLE_KIND_LABELS[angle.kind], strong: false });
  if (angle.strength) {
    tags.push({ text: `${EXTENDED_SYNTHESIS_AR.strength}: ${ANGLE_STRENGTH_LABELS[angle.strength]}`, strong: false });
  }
  if (isOpponentAngle(angle, clientSide)) tags.push({ text: extendedOpponentTagAr(angle), strong: true });
  if (angle.ocr_suspect) tags.push({ text: EXTENDED_SYNTHESIS_AR.ocrSuspect, strong: false });
  return tags;
}

/** What the card unfolds to (label, text); empty = nothing to unfold (a plain card). */
export function angleDetails(angle: ExtendedAngle): [string, string][] {
  const details: [string, string][] = [];
  if (angle.argument) details.push([EXTENDED_SYNTHESIS_AR.argument, angle.argument]);
  if (angle.legal_question) details.push([EXTENDED_SYNTHESIS_AR.legalQuestion, angle.legal_question]);
  if (angle.weakness) details.push([EXTENDED_SYNTHESIS_AR.weakness, angle.weakness]);
  if (angle.sections.length) details.push([EXTENDED_SYNTHESIS_AR.sections, angle.sections.join("، ")]);
  return details;
}

/** The header's reference count: the loaded list when it has rows, else
 *  `metadata.ref_count` (web AgentSearchViewer `refCount`). */
export function leadRefCount(refs: { pending: boolean; count: number }, metaRefCount: number | null): number | null {
  return !refs.pending && refs.count > 0 ? refs.count : metaRefCount;
}

/** Below the answer: anything to show at all (web: the trail renders null otherwise). */
export function hasTrail(data: ExtendedSynthesis): boolean {
  return data.resolved.length > 0 || data.gaps.length > 0 || data.left_out.length > 0 || data.reports.length > 0;
}

/** The conversation's item ids when its FULL list is loaded; `null` while it
 *  loads or when it is truncated (then every id is trusted). */
export function knownItemIds(list: { items: readonly { item_id: string }[]; total: number } | undefined): Set<string> | null {
  if (!list || list.items.length < list.total) return null;
  return new Set(list.items.map((i) => i.item_id));
}

/** The child item a report card / «بحث n» chip opens, or null (not offered):
 *  no conversation, no published item, or the full list lacks it (deleted). */
export function childReportTarget(
  conversationId: string | null,
  report: Pick<ExtendedReport, "item_id"> | undefined,
  known: ReadonlySet<string> | null,
): string | null {
  const itemId = report?.item_id;
  if (!conversationId || !itemId) return null;
  return known === null || known.has(itemId) ? itemId : null;
}
