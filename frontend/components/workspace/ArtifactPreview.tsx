"use client";

import { useState, type ReactNode } from "react";
import { Check, Copy } from "lucide-react";
import { Button } from "@/components/ui/button";
import { ScrollArea } from "@/components/ui/scroll-area";
import { MarkdownRenderer } from "@/components/chat/MarkdownRenderer";
import { CopyMenu } from "@/components/common/CopyMenu";
import { cn } from "@/lib/utils";
import type { WiLinks } from "@/lib/markdown/remark-wi-links";

interface ArtifactPreviewProps {
  /** Raw markdown body. Copy button copies this string verbatim. */
  content: string;
  /**
   * When provided, the copy button writes THIS string to the clipboard
   * instead of ``content``. The rendered body still shows ``content`` — this
   * lets a viewer copy more than what's rendered here (e.g. AgentSearchViewer
   * appends its sibling reference list, which lives in ``footer``, not in the
   * markdown body). Falls back to ``content`` when undefined.
   */
  copyContent?: string;
  /**
   * Extra action(s) rendered to the start (RTL: left) of the copy button —
   * e.g. a preview/edit toggle on NoteEditor.
   */
  headerActions?: ReactNode;
  /**
   * Content rendered BEFORE the markdown body, inside the same scroll
   * viewport. Used by AgentSearchViewer for the «بحث شامل» merged answer's
   * header + scoreboard (ExtendedSynthesisSections). Omitted → nothing.
   */
  header?: ReactNode;
  /**
   * Additional content rendered after the markdown body, inside the same
   * scroll viewport. Used by AgentSearchViewer to append the ReferencePanel.
   */
  footer?: ReactNode;
  /** Hide the floating toolbar (used when the parent renders its own). */
  hideToolbar?: boolean;
  className?: string;
  /** Override the copy button label / aria-label. Default: "نسخ". */
  copyLabel?: string;
  /**
   * When true (default) the toolbar «نسخ» is a ``CopyMenu`` offering «نسخ»
   * (markdown) and «النسخ لناجز» (plain text). ``false`` keeps the single
   * markdown-only button — public blog / answer pages opt out (plan
   * najiz_plain_copy, decision 7).
   */
  plainCopy?: boolean;
  /**
   * When provided, ``[n]`` markers inside ``content`` become clickable
   * ``CitationMarker`` buttons. AgentSearchViewer wires this to scroll its
   * sibling ``ReferencePanel`` to the matching card. Other viewers (notes,
   * convo_context, references) omit it and the markers stay as plain text.
   */
  onCitationClick?: (n: number) => void;
  /**
   * When provided, each ``[n]`` renders as whatever this returns (it wins over
   * ``onCitationClick``, ``MarkdownRenderer.renderCitation``). AgentSearchViewer
   * wires it only for a completion report, whose carried sources cite as the
   * «WI-n» chip. Keep it identity-stable.
   */
  renderCitation?: (n: number) => ReactNode;
  /**
   * When provided, the report's file-ref tags (``[F1·S7]`` / ``[F1]``) render
   * as whatever this returns (``null`` hides one). AgentSearchViewer wires it
   * to ``FileRefChip``. Omitted → the tags stay as plain text. Keep it
   * identity-stable (a ``MarkdownRenderer`` memo dependency).
   */
  renderFileRef?: (ref: string) => ReactNode;
  /**
   * When provided, a card alias in ``content`` (``WI-3``) links to that card
   * in the pane (``MarkdownRenderer.wiLinks``). AgentSearchViewer wires it;
   * omitted → the alias stays plain text. Keep it identity-stable.
   */
  wiLinks?: WiLinks;
  /** Test hook. */
  "data-testid"?: string;
}

/**
 * Unified markdown preview for any workspace artifact (search result,
 * convo_context, note preview, references, source popup, future kinds).
 *
 * Renders ``content`` through the chat ``MarkdownRenderer`` — so ``#``,
 * ``##``, lists, bold, tables all render properly instead of leaking raw
 * markers — and exposes a "نسخ" menu in the upper start corner: «نسخ» copies
 * the raw markdown string, «النسخ لناجز» a plain-text rendering of it. Neither
 * copies rendered HTML or rewritten citations, so the user always gets back
 * what was authored / stored.
 *
 * Layout: floating toolbar pinned to the top-start of the viewport (RTL
 * adjusted), markdown body in a scrollable padded column underneath, optional
 * ``footer`` slot for the reference panel.
 */
export function ArtifactPreview({
  content,
  copyContent,
  headerActions,
  header,
  footer,
  hideToolbar = false,
  className,
  copyLabel = "نسخ",
  plainCopy = true,
  onCitationClick,
  renderCitation,
  renderFileRef,
  wiLinks,
  "data-testid": testId,
}: ArtifactPreviewProps) {
  // Single-button path only (``plainCopy={false}``) — CopyMenu owns its own
  // copied state.
  const [copied, setCopied] = useState(false);

  const handleCopy = async () => {
    try {
      await navigator.clipboard.writeText(copyContent ?? content ?? "");
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1500);
    } catch {
      // Clipboard API can fail on insecure contexts or denied permissions;
      // fail silently rather than throw — the user can still select & copy
      // by hand. We don't surface an error toast because the affordance is
      // a nice-to-have, not a primary action.
    }
  };

  // Body presence drives the empty-state placeholder; copy enablement keys off
  // whatever will actually be written (``copyContent`` may carry refs even when
  // the body is blank).
  const hasContent = (content ?? "").trim().length > 0;
  const hasCopyText = (copyContent ?? content ?? "").trim().length > 0;

  return (
    <div className={cn("relative flex flex-1 min-h-0 flex-col", className)} dir="rtl">
      {!hideToolbar && (
        <div
          className={cn(
            "pointer-events-none absolute end-3 top-3 z-10 flex items-center gap-1.5",
            "rtl:flex-row-reverse",
          )}
        >
          {headerActions ? (
            <div className="pointer-events-auto flex items-center gap-1.5">
              {headerActions}
            </div>
          ) : null}
          {plainCopy ? (
            <CopyMenu
              variant="toolbar"
              text={copyContent ?? content ?? ""}
              label={copyLabel}
            />
          ) : (
            <Button
              type="button"
              variant="secondary"
              size="sm"
              onClick={handleCopy}
              disabled={!hasCopyText}
              aria-label={copied ? "تم النسخ" : copyLabel}
              className={cn(
                "pointer-events-auto h-7 gap-1.5 px-2 text-xs shadow-sm",
                "bg-background/80 backdrop-blur supports-[backdrop-filter]:bg-background/60",
              )}
            >
              {copied ? (
                <>
                  <Check className="h-3 w-3" />
                  <span>تم النسخ</span>
                </>
              ) : (
                <>
                  <Copy className="h-3 w-3" />
                  <span>{copyLabel}</span>
                </>
              )}
            </Button>
          )}
        </div>
      )}

      <ScrollArea className="flex-1" data-testid={testId}>
        {/* Extra top padding only when the floating toolbar overlaps the body;
            hidden-toolbar callers (action-bar viewers) use even padding.
            `max-md:pb-20` clears the action bar, which is docked to the
            viewport bottom below `md` (WorkspaceItemActionBar §3.6) — without
            it the last lines of the artifact sit under the bar. */}
        <div
          className={cn("p-6 max-md:pb-20", hideToolbar ? "pt-6" : "pt-12")}
          dir="rtl"
        >
          {header}
          {hasContent ? (
            <MarkdownRenderer
              content={content}
              onCitationClick={onCitationClick}
              renderCitation={renderCitation}
              renderFileRef={renderFileRef}
              wiLinks={wiLinks}
            />
          ) : (
            <p className="text-sm text-muted-foreground">لا يوجد محتوى للعرض.</p>
          )}
          {footer}
        </div>
      </ScrollArea>
    </div>
  );
}
