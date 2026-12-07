"use client";

import { useEffect, useState } from "react";
import { Check, FileText } from "lucide-react";

import { formatElapsedAr } from "@/components/chat/StageCard";
import { cn } from "@/lib/utils";

/**
 * A sped-up replay of ONE real search run, for the learn pages: the user's
 * message, then the search card — its header line as the app draws it
 * («title › detail▍ … extras · mm:ss») over a short checklist of what the run
 * does. Pure data in, so each page keeps its run's numbers (and where they
 * came from) next to the rest of its example:
 *   /learn/deep-search            DeepSearchView `DEEP_REPLAY`
 *   /learn/comprehensive-search   ComprehensiveSearchView `SHAMIL_REPLAY`
 *
 * Every second in a script is the REAL run's (card time, or time since the run
 * started); the replay only compresses it (`marks`), so the timer on the card
 * shows the real time at each point — the caption says so.
 */

export interface ReplayRow {
  label: string;
  /** Real seconds: active from `from`, done from `to` (`to` 0 = done from the start). */
  from: number;
  to: number;
}

export interface ReplayScript {
  /** First word of the card's header («بحث عميق» / «بحث شامل»). */
  title: string;
  question: string;
  /** File chip on the user's message, when the run had one. */
  attachment?: string;
  /** Real seconds → replay ms, piecewise-linear; the last mark ends the run. */
  marks: ReadonlyArray<readonly [realS: number, replayMs: number]>;
  /** The header detail from each real second on. */
  details: ReadonlyArray<readonly [realS: number, text: string]>;
  /** Counts before the timer from each real second on («55 مصدرًا»…). */
  extras: ReadonlyArray<readonly [realS: number, text: string]>;
  rows: readonly ReplayRow[];
  /** Screen-reader text for the whole replay (the motion is aria-hidden). */
  srText: string;
  caption: string;
}

/** How long the finished card stays before the replay starts again. */
const HOLD_MS = 4000;
const TICK_MS = 100;
const DONE_LINE = "اكتملت الإجابة";

function realSecondsAt(marks: ReplayScript["marks"], replayMs: number): number {
  for (let i = 1; i < marks.length; i += 1) {
    const [s0, m0] = marks[i - 1];
    const [s1, m1] = marks[i];
    if (replayMs <= m1) return s0 + ((replayMs - m0) / (m1 - m0)) * (s1 - s0);
  }
  return marks[marks.length - 1][0];
}

/** The last entry whose second has been reached, or null before the first. */
function lineAt(lines: ReadonlyArray<readonly [number, string]>, realS: number): string | null {
  let text: string | null = null;
  for (const [s, line] of lines) if (realS >= s) text = line;
  return text;
}

type RowStatus = "done" | "active" | "pending";

function rowStatus(row: ReplayRow, realS: number): RowStatus {
  if (realS >= row.to) return "done";
  if (realS >= row.from) return "active";
  return "pending";
}

export function SearchReplay({ script }: { script: ReplayScript }) {
  const endS = script.marks[script.marks.length - 1][0];
  const endMs = script.marks[script.marks.length - 1][1];
  const cycleMs = endMs + HOLD_MS;
  const [replayMs, setReplayMs] = useState(0);

  useEffect(() => {
    // Reduced motion: show the finished card and never move.
    if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) {
      setReplayMs(endMs);
      return;
    }
    const startedAt = Date.now();
    const id = window.setInterval(() => {
      setReplayMs((Date.now() - startedAt) % cycleMs);
    }, TICK_MS);
    return () => window.clearInterval(id);
  }, [endMs, cycleMs]);

  const realS = Math.min(realSecondsAt(script.marks, replayMs), endS);
  const running = realS < endS;
  const detail = running ? (lineAt(script.details, realS) ?? "") : DONE_LINE;
  const extras = lineAt(script.extras, realS);

  return (
    <figure className="mx-auto w-full max-w-md">
      <figcaption className="sr-only">{script.srText}</figcaption>

      <div aria-hidden="true" className="flex flex-col gap-3">
        <div dir="rtl" className="flex flex-col items-start gap-1.5">
          {script.attachment && (
            <span className="inline-flex max-w-[85%] items-center gap-1.5 rounded-lg border border-border bg-card px-2.5 py-1 text-xs text-foreground">
              <FileText className="h-3.5 w-3.5 shrink-0 text-primary" />
              <span className="truncate">{script.attachment}</span>
            </span>
          )}
          <p className="w-fit max-w-[85%] rounded-2xl bg-muted px-4 py-2.5 text-start text-sm leading-[1.75] text-foreground">
            {script.question}
          </p>
        </div>

        <div
          dir="rtl"
          className="overflow-hidden rounded-xl border border-border bg-card text-start shadow-sm"
        >
          {/* Header line — the app card's: title › detail▍ … extras · timer. */}
          <div className="flex items-center gap-2 whitespace-nowrap border-b border-border px-3 py-1.5 font-code text-xs leading-5 text-muted-foreground">
            <span className="shrink-0 font-bold text-foreground">{script.title}</span>
            <span className="shrink-0 text-text-subtle">›</span>
            <span className="flex min-w-0 flex-1 items-center gap-0.5">
              <span
                key={detail}
                className="min-w-0 truncate animate-ds-fade-in motion-reduce:animate-none"
              >
                {detail}
              </span>
              {running && (
                <span className="h-[1.05em] w-[0.5em] shrink-0 animate-blink bg-primary motion-reduce:animate-none" />
              )}
            </span>
            <span className="flex shrink-0 items-center gap-2 tabular-nums">
              {extras && <span>{extras}</span>}
              <span>{formatElapsedAr(realS * 1000)}</span>
            </span>
          </div>

          <ol className="space-y-1 px-4 py-3">
            {script.rows.map((row) => {
              const status = rowStatus(row, realS);
              return (
                <li key={row.label} className="flex items-center gap-3 py-1">
                  <StatusMark status={status} />
                  <span
                    className={cn(
                      "text-base leading-7 transition-colors duration-300",
                      status === "pending"
                        ? "text-muted-foreground/60"
                        : "font-semibold text-foreground",
                    )}
                  >
                    {row.label}
                  </span>
                </li>
              );
            })}
          </ol>
        </div>
      </div>

      <p className="mt-3 text-center text-xs leading-6 text-muted-foreground">
        {script.caption}
      </p>
    </figure>
  );
}

function StatusMark({ status }: { status: RowStatus }) {
  if (status === "done") {
    return (
      <span className="flex h-5 w-5 shrink-0 items-center justify-center rounded-full bg-primary text-primary-foreground">
        <Check className="h-3 w-3" strokeWidth={3} />
      </span>
    );
  }
  if (status === "active") {
    return (
      <span className="flex h-5 w-5 shrink-0 items-center justify-center rounded-full border-2 border-primary">
        <span className="h-2 w-2 animate-pulse rounded-full bg-primary motion-reduce:animate-none" />
      </span>
    );
  }
  return <span className="h-5 w-5 shrink-0 rounded-full border-2 border-border" />;
}
