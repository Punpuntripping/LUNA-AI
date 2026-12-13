// «افتح …» under an answer — the web button's own pure parts
// (.claude/plans/sources_button_outputs.md §1). WHICH cards it lists and the
// «من مستنداتك» rows come from the shared rule (lib/contracts/source-outputs);
// this file ties each cited file to the card that
// opens it, and counts «الخيوط». Pure TS, unit-tested.

import { FILE_REF_TAG_RE } from "./contracts/file-refs";
import type { AngleMapSummary } from "./contracts/angles";
import type { CitedSourceFile } from "./contracts/source-outputs";

/** Non-global twin of FILE_REF_TAG_RE: `.test()` keeps no `lastIndex` between calls. */
const FILE_REF_TAG_ONCE_RE = new RegExp(FILE_REF_TAG_RE.source, "i");

/**
 * Does this report body cite one of the user's files (`[F3·S7]` / `[F2]`)?
 *
 * The cheap signal that says whether `GET /workspace/{id}/file-refs` can return
 * anything: the backend writes those rows FROM these tags, so a body with no tag
 * has none and the button never asks.
 */
export function hasFileRefTag(body: string | null | undefined): boolean {
  if (!body || !body.includes("[")) return false;
  return FILE_REF_TAG_ONCE_RE.test(body);
}

/** A «من مستنداتك» row the menu can open: the file's attachment card in this conversation. */
export interface OpenableCitedFile extends CitedSourceFile {
  /** The attachment's workspace item (opens it in «المخرجات» › «الملفات»). */
  itemId: string;
}

/**
 * Ties each cited file (by its WI number) to the conversation's attachment card.
 * A file whose card is not in the conversation's list (removed since) cannot be
 * opened from here, so it is left out rather than shown dead.
 */
export function openableCitedFiles(
  files: readonly CitedSourceFile[],
  attachmentIdByWi: ReadonlyMap<number, string>,
): OpenableCitedFile[] {
  const out: OpenableCitedFile[] = [];
  for (const file of files) {
    const itemId = attachmentIdByWi.get(file.wi_seq);
    if (itemId) out.push({ ...file, itemId });
  }
  return out;
}

/**
 * «الخيوط — n خيوط»: the threads of the conversation's angle maps that include
 * at least one cited file. A map is counted once however many of its files are
 * cited (two files sharing one map = one map). 0 = no row (no map, or a plan
 * without «الخيوط»).
 */
export function citedThreadCount(
  maps: readonly Pick<AngleMapSummary, "map_id" | "documents" | "angle_count">[],
  files: readonly Pick<OpenableCitedFile, "wi_seq" | "itemId">[],
): number {
  if (files.length === 0) return 0;
  const itemIds = new Set(files.map((f) => f.itemId));
  const wis = new Set(files.map((f) => f.wi_seq));
  const counted = new Set<string>();
  let total = 0;
  for (const map of maps) {
    if (counted.has(map.map_id)) continue;
    const covers = map.documents.some(
      (d) => itemIds.has(d.item_id) || (d.wi_seq != null && wis.has(d.wi_seq)),
    );
    if (!covers) continue;
    counted.add(map.map_id);
    total += Math.max(0, map.angle_count);
  }
  return total;
}
