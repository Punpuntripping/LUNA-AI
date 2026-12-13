// The Arabic names of a workspace card — its pill in «المخرجات» (WorkspaceCard),
// the «افتح ال…» button under an answer and the rows of its «افتح المصادر» menu
// (MessageBubble). One file, so the button names a card by exactly what the card
// calls itself. Pure TS.
//
// «بحث عميق» (owner 2026-12-13, .claude/plans/sources_button_outputs.md §2): the
// in-app name of a deep search report (stored subtype `legal_synthesis`, which
// does not change). The public share / blog pages keep «تحليل قانوني» (Q7) —
// they carry their own maps (BlogArticleView, PublicAnswerView).

import type { WorkspaceItemKind } from "./contracts/agents";

/** The card's pill when its subtype has no name of its own. */
export const WORKSPACE_KIND_LABEL: Record<WorkspaceItemKind, string> = {
  attachment: "مرفق",
  note: "ملاحظة",
  agent_search: "بحث",
  agent_writing: "مسودة",
  convo_context: "ملخص المحادثة",
  references: "مراجع",
  pinned_texts: "نصوص مثبّتة",
};

/** The card's pill by `metadata.subtype` — wins over the kind. */
export const WORKSPACE_SUBTYPE_LABEL: Record<string, string> = {
  report: "تقرير",
  contract: "عقد",
  memo: "مذكرة",
  summary: "ملخص",
  memory_file: "ذاكرة",
  legal_opinion: "رأي قانوني",
  legal_synthesis: "بحث عميق",
  // The merged answer of an extended search (lib/contracts/extended-synthesis).
  extended_synthesis: "بحث شامل",
  // The «النصوص المثبّتة» card stores its kind as its subtype too; without this
  // line the pill showed the raw key.
  pinned_texts: WORKSPACE_KIND_LABEL.pinned_texts,
};

/** WorkspaceCard's pill: the subtype's name, else the raw subtype, else the kind's name. */
export function workspaceCardLabel(
  kind: WorkspaceItemKind,
  subtype: string | null | undefined,
): string {
  if (subtype) return WORKSPACE_SUBTYPE_LABEL[subtype] ?? subtype;
  return WORKSPACE_KIND_LABEL[kind];
}

/**
 * The small kind label on a row of the «افتح المصادر» menu: «بحث شامل» /
 * «بحث عميق» / «نتيجة البحث» (a quick search) / «مسودة» (every draft, whatever
 * its template). A reply with no output lists its other cards (owner Q1):
 * those keep their pill's name.
 */
export function sourceKindLabel(
  kind: WorkspaceItemKind,
  subtype: string | null | undefined,
): string {
  if (kind === "agent_writing") return WORKSPACE_KIND_LABEL.agent_writing;
  if (kind === "agent_search") {
    return (subtype && WORKSPACE_SUBTYPE_LABEL[subtype]) || "نتيجة البحث";
  }
  return (subtype && WORKSPACE_SUBTYPE_LABEL[subtype]) || WORKSPACE_KIND_LABEL[kind];
}

/**
 * Arabic name of a card WITH the definite article, for «افتح ال…».
 *
 * A lookup, not morphology — same reasoning as ReferencePanel's
 * DEFINITE_DOC_TYPE: «ملخص المحادثة» and «نتيجة البحث» are already definite by
 * إضافة and take no «ال» at all, so prefixing programmatically would mangle
 * them. Subtype wins over kind because it is what the reader recognises: the
 * card they are about to open says «بحث عميق», not «بحث».
 */
const DEFINITE_SUBTYPE: Record<string, string> = {
  report: "التقرير",
  contract: "العقد",
  memo: "المذكرة",
  summary: "الملخص",
  memory_file: "الذاكرة",
  legal_opinion: "الرأي القانوني",
  legal_synthesis: "البحث العميق",
  extended_synthesis: "البحث الشامل",
};

const DEFINITE_KIND: Record<WorkspaceItemKind, string> = {
  attachment: "المرفق",
  note: "الملاحظة",
  agent_search: "نتيجة البحث",
  agent_writing: "المسودة",
  convo_context: "ملخص المحادثة",
  references: "المراجع",
  pinned_texts: "النصوص المثبّتة",
};

/** «البحث العميق» … ; «المصدر» when the card is not known (yet). */
export function definiteWorkspaceName(
  entry: { kind: WorkspaceItemKind; subtype?: string | null } | undefined,
): string {
  if (!entry) return "المصدر";
  const bySubtype = entry.subtype ? DEFINITE_SUBTYPE[entry.subtype] : undefined;
  return bySubtype ?? DEFINITE_KIND[entry.kind] ?? "المصدر";
}
