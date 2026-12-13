"use client";

import { cn } from "@/lib/utils";
import { wiChipClassName } from "@/components/workspace/WiBadge";

interface WiCitationChipProps {
  /** The reference number the report cites (its card in «المراجع»). */
  n: number;
  /** The ``wi_seq`` of the earlier search the source was carried from. */
  seq: number;
  onClick?: (n: number) => void;
}

/**
 * A carried source's citation in a completion report — «WI-1» in place of
 * «[n]» (supplementary_search.md D23). It names the earlier search the source
 * came from, and opens the source exactly as «[n]» does: ``onClick(n)``
 * focuses reference card ``n``. The card itself keeps its number.
 *
 * LTR + isolated bidi, as ``CitationMarker``, so «WI-1» never reads «1-WI»
 * between Arabic words.
 */
export function WiCitationChip({ n, seq, onClick }: WiCitationChipProps) {
  return (
    <button
      type="button"
      dir="ltr"
      style={{ unicodeBidi: "isolate" }}
      onClick={() => onClick?.(n)}
      disabled={!onClick}
      aria-label={`فتح المرجع رقم ${n} — مصدر من WI-${seq}`}
      title={`مصدر من بحث سابق (WI-${seq}) — المرجع ${n}`}
      className={cn(wiChipClassName(!!onClick), "mx-0.5 align-baseline")}
    >
      WI-{seq}
    </button>
  );
}
