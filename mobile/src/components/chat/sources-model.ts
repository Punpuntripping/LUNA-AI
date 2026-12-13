import { orderSourceIds, type AngleMapSummary, type CitedSourceFile } from "@contracts";

import type { ArtifactInfo, ArtifactInfoMap } from "@/chat/use-workspace-lookup";
import { definiteArtifactName, KIND_LABEL, SUBTYPE_LABEL } from "@/components/workspace/workspace-model";

// «افتح …» under an answer — the pure rules
// (.claude/plans/sources_button_outputs.md). The shared ones — what is an
// output, the order, the cited files — are `@contracts/source-outputs`; the
// rest is a port of the web's lib/source-menu.ts + lib/workspace-labels.ts
// `sourceKindLabel`. No React Native here, so `npm test` covers it.

/** The kinds the ArtifactSheet can show (agent_search / agent_writing — the outputs). */
const VIEWABLE: ReadonlySet<string> = new Set(["agent_search", "agent_writing"]);

/** The ids the sheet can show, in the given order. */
export function viewableArtifacts(ids: readonly string[] | null | undefined, info: ArtifactInfoMap | null): string[] {
  if (!info) return [];
  return (ids ?? []).filter((id) => VIEWABLE.has(info.get(id)?.kind ?? ""));
}

/**
 * The cards the button lists: `orderSourceIds` (outputs only, «البحث الشامل»
 * first, then this turn's, then the earlier ones; nothing while `info` is still
 * loading), kept to what the ArtifactSheet can open — a reply with no output
 * (only a saved memo) has no button, as before on the app (owner Q1: today's
 * button). `[n]` citations keep the reply's own, UNFILTERED ids
 * (`citationTarget`).
 */
export function sourceButtonIds(
  ownIds: readonly string[] | null | undefined,
  referencedIds: readonly string[] | null | undefined,
  info: ArtifactInfoMap | null,
): string[] {
  const ordered = orderSourceIds(ownIds ?? [], referencedIds ?? [], info ? (id) => info.get(id) : null);
  return viewableArtifacts(ordered, info);
}

/** The listed reports whose body cites the user's files — the only ones worth
 *  a `/file-refs` request (web SourcesButton `citingIds`). */
export function fileRefSourceIds(ids: readonly string[], info: ArtifactInfoMap | null): string[] {
  if (!info) return [];
  return ids.filter((id) => {
    const entry = info.get(id);
    return entry?.kind === "agent_search" && entry.citesFiles;
  });
}

/** The button's label — always the FIRST output's name: «افتح البحث الشامل» / «افتح البحث العميق». */
export function sourceButtonLabel(ids: readonly string[], info: ArtifactInfoMap | null): string {
  return `افتح ${definiteArtifactName(info?.get(ids[0]))}`;
}

/**
 * A list row's small kind label (web `sourceKindLabel`): «بحث شامل» / «بحث
 * عميق» / «نتيجة البحث» (a quick search, no subtype) / «مسودة» (every draft,
 * whatever its template); another kind its pill's name. Never a raw key.
 */
export function sourceKindLabel(entry: Pick<ArtifactInfo, "kind" | "subtype"> | undefined): string {
  if (!entry) return "";
  if (entry.kind === "agent_writing") return KIND_LABEL.agent_writing;
  const bySubtype = entry.subtype ? SUBTYPE_LABEL[entry.subtype] : undefined;
  if (entry.kind === "agent_search") return bySubtype ?? definiteArtifactName({ kind: "agent_search" });
  return bySubtype ?? KIND_LABEL[entry.kind] ?? "";
}

/** A «من مستنداتك» row the list can open: the file's attachment card here. */
export interface OpenableCitedFile extends CitedSourceFile {
  /** The attachment's workspace item (opens in «المخرجات» › «الملفات»). */
  itemId: string;
}

/**
 * Ties each cited file (by its WI number) to the conversation's attachment
 * card (web `openableCitedFiles`). A file whose card is not in the list
 * (removed since) cannot be opened from here, so it is left out — never a
 * dead row.
 */
export function openableCitedFiles(
  files: readonly CitedSourceFile[],
  info: ArtifactInfoMap | null,
): OpenableCitedFile[] {
  if (files.length === 0 || !info) return [];
  const byWi = new Map<number, string>();
  for (const [id, entry] of info) {
    if (entry.kind === "attachment" && entry.wiSeq != null) byWi.set(entry.wiSeq, id);
  }
  const out: OpenableCitedFile[] = [];
  for (const file of files) {
    const itemId = byWi.get(file.wi_seq);
    if (itemId) out.push({ ...file, itemId });
  }
  return out;
}

/**
 * «الخيوط — n خيوط» (web `citedThreadCount`): the threads of the
 * conversation's maps that include a cited file (by attachment id or WI
 * number); a map two cited files share counts once. 0 = no row — no map (a
 * plan without «الخيوط»), or none covers them.
 */
export function citedThreadCount(
  files: readonly Pick<OpenableCitedFile, "wi_seq" | "itemId">[],
  maps: readonly Pick<AngleMapSummary, "map_id" | "documents" | "angle_count">[],
): number {
  if (files.length === 0) return 0;
  const itemIds = new Set(files.map((f) => f.itemId));
  const wis = new Set(files.map((f) => f.wi_seq));
  const counted = new Set<string>();
  let total = 0;
  for (const map of maps) {
    if (counted.has(map.map_id)) continue;
    const covers = map.documents.some((d) => itemIds.has(d.item_id) || (d.wi_seq != null && wis.has(d.wi_seq)));
    if (!covers) continue;
    counted.add(map.map_id);
    total += Number.isFinite(map.angle_count) ? Math.max(0, map.angle_count) : 0;
  }
  return total;
}
