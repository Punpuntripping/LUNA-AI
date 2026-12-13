"use client";

import { useMemo } from "react";
import { BookOpen, ChevronDown, FileSearch, FileText, Loader2, PenLine } from "lucide-react";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { WiBadge } from "@/components/workspace/WiBadge";
import { DemoFilesScope, useAngleMapList, useFilesStatus } from "@/hooks/use-files";
import { useWorkspaceItemsFileRefs } from "@/hooks/use-workspace-item-file-refs";
import { citedSourceFiles, SOURCE_OUTPUTS_AR } from "@/lib/contracts/source-outputs";
import {
  citedThreadCount,
  openableCitedFiles,
  type OpenableCitedFile,
} from "@/lib/source-menu";
import { definiteWorkspaceName, sourceKindLabel } from "@/lib/workspace-labels";
import { cn } from "@/lib/utils";
import type { ArtifactLookup } from "@/components/chat/MessageBubble";

interface SourcesButtonProps {
  conversationId: string;
  /** The cards the button lists, in order (`orderSourceIds`). */
  ids: string[];
  artifactLookup?: ArtifactLookup;
  /** The shared demo conversation: «الخيوط» are open to every viewer there. */
  isDemo?: boolean;
  /** Open a card in the pane (a card, or a cited file's attachment). */
  onOpenArtifact?: (itemId: string) => void;
  /** Open «المخرجات» › «الملفات» › «الخيوط». */
  onOpenThreads?: () => void;
}

/**
 * «افتح …» — the ONE green button under an answer
 * (.claude/plans/sources_button_outputs.md §1, owner decisions Q1–Q7).
 *
 * Always a split button (owner 12-13: every answer, writer drafts included; no
 * «افتح المصادر (n)» anywhere): the label names and opens the FIRST card — on a
 * «بحث شامل» that is the merged answer («افتح البحث الشامل WI-7») — and the
 * attached ▾ opens the list. Deliberately the loudest thing in the row and
 * styled like the library's «فتح النظام في ريحان» CTA: for a legal answer the
 * source IS the answer's backing.
 *
 * The list: the cards (title · kind · WI badge), then «من مستنداتك» — one mauve
 * row per file the listed reports cite (Q5) — and one «الخيوط» row when those
 * files have threads (paid plans; free users have none, so no row).
 */
export function SourcesButton({ isDemo = false, ...props }: SourcesButtonProps) {
  if (props.ids.length === 0) return null;
  return (
    // Same scope as the pane's: in a demo «الخيوط» read as on for everyone.
    <DemoFilesScope demo={isDemo}>
      <SourcesButtonBody {...props} />
    </DemoFilesScope>
  );
}

const BASE_BUTTON_CLASS = "h-8 gap-1.5 px-3 text-xs";

function SourcesButtonBody({
  conversationId,
  ids,
  artifactLookup,
  onOpenArtifact,
  onOpenThreads,
}: Omit<SourcesButtonProps, "isDemo">) {
  // The listed reports whose body cites the user's files — the only ones worth
  // a `/file-refs` request (cached for good, shared with the pane's report view).
  const citingIds = useMemo(
    () =>
      ids.filter((id) => {
        const entry = artifactLookup?.[id];
        return entry?.kind === "agent_search" && entry.hasFileRefs === true;
      }),
    [ids, artifactLookup],
  );
  const { rowsPerItem, pending: filesPending } = useWorkspaceItemsFileRefs(citingIds);

  // A cited file opens its attachment card: WI number → that card's id.
  const files = useMemo<OpenableCitedFile[]>(() => {
    if (citingIds.length === 0) return [];
    const attachmentIdByWi = new Map<number, string>();
    for (const [itemId, entry] of Object.entries(artifactLookup ?? {})) {
      if (entry.kind === "attachment" && entry.wi_seq != null) {
        attachmentIdByWi.set(entry.wi_seq, itemId);
      }
    }
    return openableCitedFiles(citedSourceFiles(rowsPerItem), attachmentIdByWi);
  }, [citingIds.length, rowsPerItem, artifactLookup]);

  // «الخيوط»: the conversation's maps (the list the pane reads), asked only
  // once a file is cited; off for this user → no maps → no row.
  const { angleMaps } = useFilesStatus();
  const { data: mapList } = useAngleMapList(conversationId, { enabled: files.length > 0 });
  const threadCount = useMemo(
    () => (angleMaps ? citedThreadCount(mapList?.maps ?? [], files) : 0),
    [angleMaps, mapList, files],
  );

  const open = (itemId: string) => onOpenArtifact?.(itemId);

  const id = ids[0];
  const entry = artifactLookup?.[id];
  const seq = entry?.wi_seq;
  const label = (
    <Button
      size="sm"
      // Tour anchor `artifact-chip` (step 1) — the «افتح البحث الشامل WI-6»
      // CTA the user is asked to click. Inert attribute, on this label only
      // (never the ▾); one button renders per message.
      data-tour="artifact-chip"
      className={cn(BASE_BUTTON_CLASS, "rounded-e-none")}
      onClick={() => open(id)}
    >
      <BookOpen className="h-3.5 w-3.5" />
      افتح {definiteWorkspaceName(entry)}
      {/* The alias the reply body may have named («… (WI-1)»). Plain dimmed
          text rather than a WiBadge — inside a solid primary CTA a bordered
          grey pill reads as a second button. */}
      {seq !== null && seq !== undefined && (
        <span dir="ltr" className="font-mono text-xs opacity-70">
          WI-{seq}
        </span>
      )}
    </Button>
  );
  return (
    <div className="inline-flex items-stretch">
      {label}
      <DropdownMenu>
        <DropdownMenuTrigger asChild>
          <Button
            size="sm"
            aria-label={SOURCE_OUTPUTS_AR.moreSources}
            className="h-8 rounded-s-none border-s border-primary-foreground/25 px-1.5"
          >
            <ChevronDown className="h-3.5 w-3.5" />
          </Button>
        </DropdownMenuTrigger>
        <SourcesMenu
          ids={ids}
          artifactLookup={artifactLookup}
          files={files}
          filesPending={filesPending}
          threadCount={threadCount}
          onOpen={open}
          onOpenThreads={onOpenThreads}
        />
      </DropdownMenu>
    </div>
  );
}

function SourcesMenu({
  ids,
  artifactLookup,
  files,
  filesPending,
  threadCount,
  onOpen,
  onOpenThreads,
}: {
  ids: string[];
  artifactLookup?: ArtifactLookup;
  files: OpenableCitedFile[];
  filesPending: boolean;
  threadCount: number;
  onOpen: (itemId: string) => void;
  onOpenThreads?: () => void;
}) {
  const showFiles = files.length > 0 || filesPending;
  return (
    <DropdownMenuContent align="start" className="min-w-[240px] max-w-[min(360px,90vw)]">
      {ids.map((id) => {
        const entry = artifactLookup?.[id];
        const Icon = entry?.kind === "agent_writing" ? PenLine : FileSearch;
        return (
          <DropdownMenuItem key={id} onClick={() => onOpen(id)} className="gap-1.5 text-xs">
            <Icon className="h-3 w-3 shrink-0 text-muted-foreground" />
            <span className="min-w-0 flex-1 truncate">
              {entry?.title || definiteWorkspaceName(entry)}
            </span>
            {entry && (
              <span className="shrink-0 text-xs text-muted-foreground">
                {sourceKindLabel(entry.kind, entry.subtype)}
              </span>
            )}
            {/* Alias at the row's end: with several cards on one turn this is
                what tells «WI-2» from «WI-3» before opening either. */}
            <WiBadge seq={entry?.wi_seq} />
          </DropdownMenuItem>
        );
      })}

      {showFiles && (
        <>
          <DropdownMenuSeparator />
          <DropdownMenuLabel className="px-2 py-1 text-xs font-semibold text-muted-foreground">
            {SOURCE_OUTPUTS_AR.filesGroup}
          </DropdownMenuLabel>
          {files.length === 0 ? (
            <div className="flex items-center gap-1.5 px-2 py-1.5 text-xs text-muted-foreground">
              <Loader2 className="h-3 w-3 animate-spin" />
              جارٍ التحميل…
            </div>
          ) : (
            files.map((file) => (
              // The user's own material is mauve everywhere (their bubble, the
              // «من مستنداتك» chips in a report): --file-ref-*.
              <DropdownMenuItem
                key={file.wi_seq}
                onClick={() => onOpen(file.itemId)}
                className={cn(
                  "mt-0.5 gap-1.5 bg-file-ref text-xs text-file-ref-fg",
                  "focus:bg-file-ref-hover focus:text-file-ref-fg",
                )}
              >
                <FileText className="h-3 w-3 shrink-0" />
                <span className="min-w-0 flex-1 truncate">
                  {file.doc_title || "مستند مرفق"}
                </span>
                <span className="shrink-0 text-xs opacity-80">
                  {SOURCE_OUTPUTS_AR.sections(file.section_count)}
                </span>
                <WiBadge seq={file.wi_seq} />
              </DropdownMenuItem>
            ))
          )}
          {threadCount > 0 && (
            <DropdownMenuItem onClick={() => onOpenThreads?.()} className="mt-0.5 gap-1.5 text-xs">
              {/* The «الخيوط» pair — mauve (for the client) + sky (against). */}
              <span aria-hidden="true" className="flex shrink-0 items-center gap-0.5">
                <span className="h-2 w-2 rounded-full bg-thread-mauve-line" />
                <span className="h-2 w-2 rounded-full bg-thread-sky-line" />
              </span>
              <span className="min-w-0 flex-1 truncate">
                {SOURCE_OUTPUTS_AR.threads(threadCount)}
              </span>
            </DropdownMenuItem>
          )}
        </>
      )}
    </DropdownMenuContent>
  );
}
