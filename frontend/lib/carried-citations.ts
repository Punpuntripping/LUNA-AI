/**
 * «البحث التكميلي» — a completion report's carried sources
 * (`.claude/plans/supplementary_search.md` D23, owner 12-13).
 *
 * A completion search carries sources an earlier search kept but no report
 * cited. When the new report cites one, the body shows the earlier search's
 * card alias — the «WI-1» chip — in place of «[n]», and the chip still opens
 * that source the way «[n]» does. The reference card itself keeps its number.
 *
 * What the backend writes at publish (`metadata.supplement`):
 * - `carried`  — `[{ref_id, origin_item_id, …}]`: the sources the completion chose;
 * - `injected` — `[ref_id]`: the ones that went into the search. A source the
 *   fresh search found too keeps its fresh copy and is not carried, so only a
 *   `ref_id` in BOTH lists counts.
 *
 * A source the planner recalled (`recalled: true`, D24) is one an earlier
 * report cited and the user is asking about now. It is the new report's own
 * reference and renders as «[n]» (D25, owner 12-13).
 *
 * Pure: metadata + references + a card lookup in, `n → wi_seq` out. A source
 * whose earlier card is gone (deleted) is left out, so it renders as «[n]».
 */

interface CarriedEntry {
  ref_id?: unknown;
  origin_item_id?: unknown;
  recalled?: unknown;
}

function asRecord(value: unknown): Record<string, unknown> | null {
  return value && typeof value === "object" && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : null;
}

/** `{ref_id: origin item_id}` for every source the completion actually carried. */
export function carriedOrigins(metadata: unknown): Map<string, string> {
  const out = new Map<string, string>();
  const supplement = asRecord(asRecord(metadata)?.supplement);
  if (!supplement) return out;
  const injected = new Set(
    (Array.isArray(supplement.injected) ? supplement.injected : [])
      .filter((v): v is string => typeof v === "string" && v.length > 0),
  );
  if (injected.size === 0) return out;
  for (const raw of Array.isArray(supplement.carried) ? supplement.carried : []) {
    const entry = asRecord(raw) as CarriedEntry | null;
    if (entry?.recalled === true) continue;
    const refId = typeof entry?.ref_id === "string" ? entry.ref_id : "";
    const origin = typeof entry?.origin_item_id === "string" ? entry.origin_item_id : "";
    if (refId && origin && injected.has(refId) && !out.has(refId)) {
      out.set(refId, origin);
    }
  }
  return out;
}

/** `{reference n: the wi_seq of the card the source was carried from}`. */
export function carriedOriginByN(
  metadata: unknown,
  references: ReadonlyArray<{ n: number; ref_id: string }>,
  seqOfItem: (itemId: string) => number | null,
): Map<number, number> {
  const out = new Map<number, number>();
  const origins = carriedOrigins(metadata);
  if (origins.size === 0) return out;
  for (const ref of references) {
    const origin = origins.get(ref.ref_id);
    if (!origin) continue;
    const seq = seqOfItem(origin);
    if (typeof seq === "number" && seq > 0) out.set(ref.n, seq);
  }
  return out;
}
