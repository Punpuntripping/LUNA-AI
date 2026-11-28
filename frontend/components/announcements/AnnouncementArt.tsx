import { Bell } from "lucide-react";
import { cn } from "@/lib/utils";
import type { AnnouncementArt } from "@/components/announcements/announcement-parts";

// ─────────────────────────────────────────────────────────────────────────────
// «رسائل ريحان» drawings. Which message gets which one is decided ONLY by
// `announcementArt()` (announcement-parts.ts); every other message gets the
// generic bell — the icon of «رسائل ريحان» itself (sidebar bell, empty list).
// Wordless, brand colours only (green `primary`, mauve `file-ref`), so they
// work in light and dark.
// ─────────────────────────────────────────────────────────────────────────────

/** Threads drawn in once, on first paint; skipped under reduced motion. The
 *  class names are namespaced — the <style> is global once it is in the page. */
const DRAW_CSS = `
@keyframes rayhan-ann-draw { to { stroke-dashoffset: 0; } }
@keyframes rayhan-ann-pop { to { opacity: 1; } }
@media (prefers-reduced-motion: no-preference) {
  .rayhan-ann-draw { stroke-dasharray: 1; stroke-dashoffset: 1; animation: rayhan-ann-draw 1s var(--ease-emphasized) forwards; }
  .rayhan-ann-late { animation-delay: .55s; }
  .rayhan-ann-pop { opacity: 0; animation: rayhan-ann-pop .45s var(--ease-standard) 1.2s forwards; }
}`;

const SPLIT_THREADS: readonly { d: string; mauve: boolean }[] = [
  { d: "M354 44 C306 44 294 30 246 30", mauve: true },
  { d: "M354 44 C306 44 294 66 246 66", mauve: false },
  { d: "M354 66 C306 66 294 30 246 30", mauve: false },
  { d: "M354 66 C306 66 294 102 246 102", mauve: true },
  { d: "M354 88 C306 88 294 66 246 66", mauve: true },
  { d: "M354 88 C306 88 294 102 246 102", mauve: false },
];
const MERGE_THREADS = [
  "M218 30 C172 30 164 66 118 66",
  "M218 66 L118 66",
  "M218 102 C172 102 164 66 118 66",
];
const SEARCH_NODES = [30, 66, 102];
const FILE_SECTIONS: readonly [number, number][] = [
  [38, 34],
  [50, 26],
  [62, 30],
  [74, 22],
  [86, 28],
];
const REPORT_MAUVE: readonly [number, number][] = [
  [48, 30],
  [58, 22],
  [68, 26],
];
const REPORT_GREEN: readonly [number, number][] = [
  [48, 28],
  [58, 20],
  [68, 24],
];

/**
 * «البحث الشامل»: a file cut into sections, threads to three searches, all
 * meeting in ONE report with two columns. Physical coordinates — it reads
 * right → left like the text.
 */
export function ComprehensiveSearchArt({ className }: { className?: string }) {
  return (
    <svg viewBox="0 0 440 132" fill="none" aria-hidden className={className}>
      <style>{DRAW_CSS}</style>

      <rect x="354" y="24" width="56" height="84" rx="9" className="fill-file-ref stroke-file-ref-border" strokeWidth="1.25" />
      {FILE_SECTIONS.map(([y, w], i) => (
        <rect
          key={y}
          x={400 - w}
          y={y}
          width={w}
          height="5"
          rx="2.5"
          className="fill-file-ref-fg"
          opacity={i % 2 === 0 ? 0.6 : 0.32}
        />
      ))}

      {SPLIT_THREADS.map(({ d, mauve }) => (
        <path
          key={d}
          d={d}
          pathLength={1}
          strokeWidth="1.5"
          opacity="0.75"
          className={cn("rayhan-ann-draw", mauve ? "stroke-file-ref-fg" : "stroke-primary")}
        />
      ))}

      {SEARCH_NODES.map((cy) => (
        <g key={cy}>
          <circle cx="232" cy={cy} r="14" strokeWidth="1.5" className="fill-card stroke-primary" />
          <circle cx="230" cy={cy - 2} r="4.5" strokeWidth="1.6" className="stroke-primary" />
          <path d={`M233.4 ${cy + 1.4} L237 ${cy + 5}`} strokeWidth="1.6" strokeLinecap="round" className="stroke-primary" />
        </g>
      ))}

      {MERGE_THREADS.map((d) => (
        <path key={d} d={d} pathLength={1} strokeWidth="2" className="rayhan-ann-draw rayhan-ann-late stroke-primary" />
      ))}

      <g className="rayhan-ann-pop">
        <rect x="30" y="18" width="88" height="96" rx="11" strokeWidth="1.5" className="fill-card stroke-primary" />
        <rect x="42" y="30" width="64" height="7" rx="3.5" className="fill-primary" />
        <path d="M74 46 V76" strokeWidth="1" className="stroke-border-strong" />
        {REPORT_MAUVE.map(([y, w]) => (
          <rect key={y} x={106 - w} y={y} width={w} height="5" rx="2.5" className="fill-file-ref-fg" opacity="0.7" />
        ))}
        {REPORT_GREEN.map(([y, w]) => (
          <rect key={y} x={72 - w} y={y} width={w} height="5" rx="2.5" className="fill-primary" opacity="0.7" />
        ))}
        <rect x="42" y="86" width="64" height="4" rx="2" className="fill-text-subtle" opacity="0.55" />
        <rect x="60" y="96" width="46" height="4" rx="2" className="fill-text-subtle" opacity="0.35" />
        <path d="M134 10 L136.2 16.8 L143 19 L136.2 21.2 L134 28 L131.8 21.2 L125 19 L131.8 16.8 Z" className="fill-file-ref-fg" opacity="0.8" />
      </g>
    </svg>
  );
}

/** «البحث الشامل» at icon size: three threads running in from the right and
 *  ending in one small report. `muted` = an already-read message. */
function ComprehensiveSearchGlyph({ muted, className }: { muted: boolean; className?: string }) {
  const thread = muted ? "stroke-text-subtle" : "stroke-file-ref-fg";
  return (
    <svg viewBox="0 0 48 48" fill="none" aria-hidden className={className}>
      <path d="M44 11 C32 11 30 24 19 24" strokeWidth="1.75" className={thread} />
      <path d="M44 24 L19 24" strokeWidth="1.75" className={muted ? "stroke-text-subtle" : "stroke-primary"} />
      <path d="M44 37 C32 37 30 24 19 24" strokeWidth="1.75" className={thread} />
      <rect x="4" y="13" width="17" height="22" rx="3.5" strokeWidth="1.5" className={muted ? "fill-card stroke-text-muted" : "fill-card stroke-primary"} />
      <rect x="8" y="18" width="9" height="2.5" rx="1.25" className={muted ? "fill-text-muted" : "fill-primary"} />
      <rect x="8" y="23" width="9" height="2" rx="1" className={muted ? "fill-text-subtle" : "fill-file-ref-fg"} opacity="0.8" />
      <rect x="11" y="27.5" width="6" height="2" rx="1" className={muted ? "fill-text-subtle" : "fill-file-ref-fg"} opacity="0.6" />
    </svg>
  );
}

/**
 * The small icon of a message: its subject's glyph when it has a drawing,
 * otherwise the generic bell. Sized by the caller's tile.
 */
export function AnnouncementIcon({
  art,
  muted,
  className,
}: {
  art: AnnouncementArt | null;
  muted: boolean;
  className?: string;
}) {
  if (art === "comprehensive-search") {
    return <ComprehensiveSearchGlyph muted={muted} className={cn("h-9 w-9", className)} />;
  }
  return (
    <Bell
      className={cn("h-5 w-5", muted ? "text-text-muted" : "text-primary", className)}
      aria-hidden
    />
  );
}
