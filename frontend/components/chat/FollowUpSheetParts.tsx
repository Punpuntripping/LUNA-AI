"use client";

import { useEffect, useState } from "react";
import { ChevronRight, Clock, MessageCircleQuestion, PenLine } from "lucide-react";
import { cn } from "@/lib/utils";
import {
  FOLLOW_UP_COPY,
  WRITER_QUESTIONS_COPY,
  writerRequestLine,
  writerWaitLabel,
  writerWaitLeft,
  type WriterRequest,
} from "@/lib/contracts/follow-up-questions";

/**
 * Who asks, at the top of the questions sheet: «أسئلة الكاتب» with what it waits
 * to do, or «أسئلة المتابعة من البحث» (writer_lead_drafts.md §3.7).
 */
export function SheetHeader({
  byWriter,
  request,
  closable,
  step,
}: {
  /** Who asked the question on screen. */
  byWriter: boolean;
  /** Set while the writer waits for the answers. */
  request: WriterRequest | undefined;
  /** The sheet draws its own ✕ over the strip's end. */
  closable: boolean;
  /** «2 من 3» with the way back (the writer's sheet; the search's has its own). */
  step: {
    index: number;
    total: number;
    onBack: () => void;
    counterId: string;
    backLabel: string;
  } | null;
}) {
  const Icon = byWriter ? PenLine : MessageCircleQuestion;
  return (
    <div
      data-testid="follow-up-owner"
      className={cn(
        "flex shrink-0 items-center gap-2 px-4 py-2 sm:px-5",
        byWriter ? "bg-info text-info-fg" : "bg-brand-soft text-brand-soft-fg",
        closable && "min-h-12 pe-12 sm:pe-12",
      )}
    >
      <Icon className="h-4 w-4 shrink-0" aria-hidden="true" />
      <div className="min-w-0 flex-1 leading-normal">
        <p className="text-sm font-bold">
          {byWriter ? WRITER_QUESTIONS_COPY.title : WRITER_QUESTIONS_COPY.searchTitle}
        </p>
        {request && <p className="text-xs tabular-nums">{writerRequestLine(request)}</p>}
      </div>
      {step && (
        <span className="flex shrink-0 items-center gap-0.5 text-xs tabular-nums">
          <button
            type="button"
            onClick={step.onBack}
            disabled={step.index === 0}
            aria-label={step.backLabel}
            title={step.backLabel}
            className={cn(
              "flex h-8 w-7 items-center justify-center rounded-md disabled:opacity-35",
              "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
            )}
          >
            {/* RTL: «back» points right. */}
            <ChevronRight className="h-4 w-4" aria-hidden="true" />
          </button>
          <span id={step.counterId}>{FOLLOW_UP_COPY.counter(step.index + 1, step.total)}</span>
        </span>
      )}
    </div>
  );
}

/**
 * «الكاتب ينتظر إجاباتك، بقي نحو 10 دقائق». `onOver` fires when the wait ends while
 * the sheet is up. A sheet opened after the wait (from «الأسئلة المعلقة») has no
 * clock: the answers are still used, only nobody is waiting.
 */
export function WriterClock({ request, onOver }: { request: WriterRequest; onOver: () => void }) {
  const [left, setLeft] = useState(() => writerWaitLeft(request, Date.now()));
  const [openedInTime] = useState(left > 0);
  useEffect(() => {
    if (!openedInTime) return;
    const id = window.setInterval(() => setLeft(writerWaitLeft(request, Date.now())), 1000);
    return () => window.clearInterval(id);
  }, [openedInTime, request]);
  const over = openedInTime && left === 0;
  useEffect(() => {
    if (over) onOver();
  }, [over, onOver]);

  return (
    <span
      data-testid="writer-clock"
      className="flex min-w-[170px] flex-1 items-center gap-1.5 text-xs tabular-nums text-muted-foreground max-md:basis-full"
    >
      {left > 0 && (
        <>
          <Clock className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
          {WRITER_QUESTIONS_COPY.waiting}، {writerWaitLabel(left)}
        </>
      )}
    </span>
  );
}
