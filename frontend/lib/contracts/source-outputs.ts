// «افتح …» — which of a reply's cards the button under an answer lists,
// in what order, and the «من مستنداتك» group beneath them
// (.claude/plans/sources_button_outputs.md; owner 2026-11-29 + 2026-12-13).
//
// Shared by web (MessageBubble) and mobile (OpenArtifactButton) so the two
// apps can never disagree on what counts as a source. Pure TS (README rules).

import type { WorkspaceItemKind } from "./agents";
import { EXTENDED_SYNTHESIS_SUBTYPE } from "./extended-synthesis";
import type { FileRefRow } from "./file-refs";

/** What the button needs to know about one card. */
export interface SourceCardInfo {
  kind: WorkspaceItemKind;
  subtype?: string | null;
}

/**
 * Rayhan's OUTPUTS: every search card (quick search «نتيجة البحث», «بحث عميق»
 * = legal_synthesis, «بحث شامل» = extended_synthesis) and every writer draft.
 * Everything else — pinned texts, saved notes / memos / statute packages,
 * attachments, the conversation summary, references — is supporting material:
 * it stays in «المخرجات» but leaves the button.
 */
export function isOutputCard(card: SourceCardInfo): boolean {
  return card.kind === "agent_search" || card.kind === "agent_writing";
}

/**
 * The ids the «افتح …» button lists, in order.
 *
 * - `ownIds`: this turn's cards (`messages.artifact_ids`), in creation order.
 * - `referencedIds`: earlier cards the reply leans on
 *   (`messages.referenced_item_ids`); duplicates of `ownIds` are ignored.
 * - `lookup`: the conversation's cards by id, or `null` while that list is
 *   still loading. While loading the button shows NOTHING (returns `[]`), so
 *   its count never jumps from 2 to 1 when a pinned-texts card turns out not to
 *   be an output.
 *
 * Rules:
 * 1. Keep only outputs. «البحث الشامل» first (from this turn or an earlier
 *    one), then this turn's other outputs, then earlier outputs.
 * 2. A reply with NO output at all (e.g. only a saved memo) keeps every card,
 *    as before, so its card can still be opened from the chat (owner Q1).
 * Citation clicks must keep using the unfiltered own ids — this list is the
 * button only.
 */
export function orderSourceIds(
  ownIds: readonly string[],
  referencedIds: readonly string[],
  lookup: ((id: string) => SourceCardInfo | undefined) | null,
): string[] {
  const seen = new Set<string>();
  const combined: string[] = [];
  for (const id of [...ownIds, ...referencedIds]) {
    if (!id || seen.has(id)) continue;
    seen.add(id);
    combined.push(id);
  }
  if (combined.length === 0 || lookup === null) return [];

  const outputs = combined.filter((id) => {
    const card = lookup(id);
    return card !== undefined && isOutputCard(card);
  });
  if (outputs.length === 0) return combined;

  const isMerged = (id: string) => lookup(id)?.subtype === EXTENDED_SYNTHESIS_SUBTYPE;
  return [...outputs.filter(isMerged), ...outputs.filter((id) => !isMerged(id))];
}

/** One of the user's files an answer cites — a row of «من مستنداتك». */
export interface CitedSourceFile {
  /** The file's WI number in the conversation (opens it in «الملفات»). */
  wi_seq: number;
  doc_title: string;
  /** Distinct sections cited; 0 = only the whole document was cited. */
  section_count: number;
}

/**
 * The files the listed outputs cite, from each output's
 * `GET /workspace/{id}/file-refs` rows (pass them in the button's order).
 * Cited only (owner Q5): a file attached but never quoted is not a source.
 * Deleted files (`available: false`) drop out. Ordered by first appearance.
 */
export function citedSourceFiles(
  rowsPerOutput: readonly (readonly FileRefRow[] | null | undefined)[],
): CitedSourceFile[] {
  const byWi = new Map<number, { title: string; sections: Set<number> }>();
  for (const rows of rowsPerOutput) {
    for (const row of rows ?? []) {
      if (!row.available) continue;
      let entry = byWi.get(row.wi_seq);
      if (!entry) {
        entry = { title: row.doc_title, sections: new Set() };
        byWi.set(row.wi_seq, entry);
      }
      if (row.section_seq != null) entry.sections.add(row.section_seq);
    }
  }
  return [...byWi.entries()].map(([wi_seq, e]) => ({
    wi_seq,
    doc_title: e.title,
    section_count: e.sections.size,
  }));
}

/** Arabic counted noun, Latin digits: 1 one, 2 dual, 3–10 plural, 11+ singular accusative. */
function counted(n: number, one: string, two: string, few: string, many: string): string {
  if (n === 1) return one;
  if (n === 2) return two;
  if (n >= 3 && n <= 10) return `${n} ${few}`;
  return `${n} ${many}`;
}

export const SOURCE_OUTPUTS_AR = {
  /** Heading of the user's-files group in the list. */
  filesGroup: "من مستنداتك",
  /** «3 أقسام» beside a cited file; the whole document when no section is cited. */
  sections: (n: number): string =>
    n <= 0 ? "المستند كاملاً" : counted(n, "قسم واحد", "قسمان", "أقسام", "قسماً"),
  /** «الخيوط — 7 خيوط». */
  threads: (n: number): string =>
    `الخيوط — ${counted(n, "خيط واحد", "خيطان", "خيوط", "خيطاً")}`,
  /** aria-label of the split button's ▾. */
  moreSources: "المزيد من المصادر",
} as const;
