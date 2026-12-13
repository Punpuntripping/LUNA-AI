"use client";

import { useCallback, useMemo, useState } from "react";
import { ArtifactPreview } from "./ArtifactPreview";
import { ReferencePanel, appendReferencesForCopy } from "./ReferencePanel";
import { ShareArtifactDialog } from "./ShareArtifactDialog";
import { SaveAsBlogDialog } from "./SaveAsBlogDialog";
import { AgentOutputDisclaimer } from "./AgentOutputDisclaimer";
import { WorkspaceItemActionBar } from "./WorkspaceItemActionBar";
import { WiPreviewWall } from "./WiPreviewWall";
import {
  ExtendedSynthesisLead,
  ExtendedSynthesisTrail,
} from "./ExtendedSynthesisSections";
import {
  useConversationWorkspace,
  useSetWorkspaceItemFeedback,
} from "@/hooks/use-workspace";
import {
  useWorkspaceItemReferences,
  useWorkspaceItemReferencesHiddenCount,
  useWorkspaceItemReferencesPaidLockedCount,
} from "@/hooks/use-workspace-item-references";
import { useWorkspaceItemFileRefs } from "@/hooks/use-workspace-item-file-refs";
import { DEMO_DISABLED_HINT } from "@/hooks/use-demo-conversation";
import { FileRefChip } from "./FileRefChip";
import { FileRefList } from "./FileRefList";
import { FileRefSectionDialog } from "./FileRefSectionDialog";
import {
  canonicalFileRef,
  findFileRefTags,
  type FileRefRow,
} from "@/lib/contracts/file-refs";
import {
  isWiPreviewLocked,
  wiPreviewVisibleContent,
} from "@/lib/contracts/wi-preview";
import {
  isExtendedSynthesis,
  parseExtendedSynthesis,
} from "@/lib/contracts/extended-synthesis";
import type { WiLinks } from "@/lib/markdown/remark-wi-links";
import { carriedOriginByN } from "@/lib/carried-citations";
import { CitationMarker } from "@/components/chat/CitationMarker";
import { WiCitationChip } from "@/components/chat/WiCitationChip";
import { SHAMIL_FILE_CHIP_SECTION } from "@/components/tour/tour-content";
import { useChatStore } from "@/stores/chat-store";
import type { WorkspaceFeedback, WorkspaceItem } from "@/types";

const NO_FILE_REFS: FileRefRow[] = [];

interface AgentSearchViewerProps {
  item: WorkspaceItem;
  /**
   * Window C: when set the matching reference card scrolls into view and
   * flashes once. Set by ``openWorkspaceItemAtReference`` in the chat store
   * (chat-bubble citation marker click); cleared via ``onFlashDone``.
   */
  focusedReferenceN?: number | null;
  onFlashDone?: () => void;
  /**
   * This item lives in the ONE shared demo conversation, so the publish
   * actions change shape (plan §4.2):
   *
   * - 👍/👎 **hidden**. ``workspace_items.feedback`` is a single shared column
   *   on a single shared row — one reader's thumb would be every reader's.
   * - «مشاركة» / «حفظ كمدونة» **rendered but disabled**, with a hover hint.
   *   Act 4 of the tour points at them and explains them; it never invokes
   *   them, and hiding them would delete the thing the step points at.
   */
  isDemo?: boolean;
}

/**
 * Read-only render for ``agent_search`` items.
 *
 * The synthesis body (``content_md``) renders via the shared ``ArtifactPreview``
 * (markdown + copy button + intra-body citation clicks). The reference list
 * renders inside the same scroll viewport as a JSON-driven ``ReferencePanel``.
 *
 * Migration 049: references no longer live on ``metadata.references``. They
 * are fetched on demand from the relational ``workspace_item_references``
 * table via ``useWorkspaceItemReferences``. The response shape matches the
 * pre-049 ``Reference[]`` so the panel renders identically.
 *
 * Two citation surfaces both target the SAME reference cards:
 * - Chat-bubble ``[n]`` → ``openWorkspaceItemAtReference`` (store-driven,
 *   may also open the pane). Drives ``focusedReferenceN`` prop.
 * - Synthesis-body ``[n]`` (inside this viewer) → local state. No store
 *   round-trip needed; the pane is already open.
 *
 * Both flows feed ReferencePanel via a single coalesced ``focusedN`` value.
 * Whichever fires most recently wins; ``onFlashDone`` clears BOTH.
 *
 * WI preview lock (wi_preview_lock.md §7): a free user's locked report renders
 * the visible part only (``wiPreviewVisibleContent`` — the server's legacy line
 * stripped), ``WiPreviewWall`` right after it, the server-filtered reference
 * list with its hidden-count line, and NO مشاركة / حفظ كمدونة / PDF — نسخ
 * stays and copies the visible part. Without ``preview`` nothing changes.
 *
 * «بحث شامل» (``metadata.subtype === "extended_synthesis"``, the merger's
 * merged answer): the same body, references and action bar, plus its own
 * sections from the metadata — ``ExtendedSynthesisLead`` above the body
 * (chip + meta line, «نقاط القوة والضعف», «الجواب») and
 * ``ExtendedSynthesisTrail`` after it (settled disagreements, gaps, angles left
 * out, the child reports — each opens that report in the pane). Every other
 * subtype renders exactly as before.
 *
 * «من مستنداتك» (aggregator_file_refs.md §4.6): the body's ``[F1·S7]`` / ``[F1]``
 * tags render as neutral ``FileRefChip`` squares, the cited parts are listed
 * under «المراجع» (``FileRefList``), and both open ``FileRefSectionDialog``.
 */
export function AgentSearchViewer({
  item,
  focusedReferenceN,
  onFlashDone,
  isDemo = false,
}: AgentSearchViewerProps) {
  const previewLocked = isWiPreviewLocked(item);
  const visibleContent = wiPreviewVisibleContent(item);
  const referenceOpts = { locked: previewLocked };
  const { data: references = [], isLoading: isLoadingReferences } =
    useWorkspaceItemReferences(item.item_id, referenceOpts);
  const hiddenReferenceCount = useWorkspaceItemReferencesHiddenCount(
    item.item_id,
    referenceOpts,
  );
  const paidLockedReferenceCount = useWorkspaceItemReferencesPaidLockedCount(
    item.item_id,
    referenceOpts,
  );
  // «من مستنداتك» (aggregator_file_refs.md §4.6): the rows behind the body's
  // ``[F1·S7]`` / ``[F1]`` tags. A tag with no row — still loading, a failed
  // read, or a ref the publisher did not resolve — is hidden (display only).
  const { data: fileRefRows } = useWorkspaceItemFileRefs(item.item_id);
  const fileRefs = fileRefRows ?? NO_FILE_REFS;
  const fileRefByRef = useMemo(
    () => new Map(fileRefs.map((row) => [canonicalFileRef(row.ref_id) ?? row.ref_id, row])),
    [fileRefs],
  );
  // A preview-locked report lists only the parts its visible text cites.
  const listedFileRefs = useMemo(() => {
    if (!previewLocked) return fileRefs;
    const shown = new Set(findFileRefTags(visibleContent).flatMap((t) => t.refs));
    return fileRefs.filter((row) => shown.has(canonicalFileRef(row.ref_id) ?? row.ref_id));
  }, [fileRefs, previewLocked, visibleContent]);
  const [openFileRef, setOpenFileRef] = useState<string | null>(null);
  // Tour anchor `shamil-file-chip` («البحث الشامل» step 5): every chip of the
  // tour's section in a demo's merged answer carries it; the engine frames the
  // first in document order. Nowhere else — an ordinary report never does.
  const tagTourChips = isDemo && isExtendedSynthesis(item.metadata);
  const renderFileRef = useCallback(
    (ref: string) => {
      const row = fileRefByRef.get(ref);
      if (!row) return null;
      const tourChip = tagTourChips && row.section_seq === SHAMIL_FILE_CHIP_SECTION;
      return (
        <FileRefChip
          row={row}
          onOpen={setOpenFileRef}
          dataTour={tourChip ? "shamil-file-chip" : undefined}
        />
      );
    },
    [fileRefByRef, tagTourChips],
  );
  // «البحث التكميلي» (supplementary_search.md §8.3): the body may name an
  // earlier card («كما ظهر لنا في WI-1»), and that alias opens it in the pane.
  // The ``wi_seq → item_id`` map is NoteEditor's — the pane's own item list,
  // so a cache read. An alias with no card here (deleted, mistyped, the list
  // still loading) stays plain text, and so does the report's own alias:
  // opening the card already open would be a link that goes nowhere.
  const conversationId = item.conversation_id;
  const { data: conversationWorkspace } = useConversationWorkspace(
    conversationId ?? undefined,
  );
  const openWorkspaceItem = useChatStore((s) => s.openWorkspaceItem);
  const wiLinks = useMemo<WiLinks | undefined>(() => {
    if (!conversationId) return undefined;
    const itemIdBySeq = new Map<number, string>();
    for (const wi of conversationWorkspace?.items ?? []) {
      if (typeof wi.wi_seq === "number" && wi.item_id !== item.item_id) {
        itemIdBySeq.set(wi.wi_seq, wi.item_id);
      }
    }
    if (itemIdBySeq.size === 0) return undefined;
    return {
      resolve: (seq) => itemIdBySeq.get(seq) ?? null,
      open: (itemId) => openWorkspaceItem(conversationId, itemId),
    };
  }, [conversationId, conversationWorkspace, item.item_id, openWorkspaceItem]);
  const setFeedback = useSetWorkspaceItemFeedback();
  // null for every subtype but «بحث شامل» — those render exactly as before.
  const extended = useMemo(() => parseExtendedSynthesis(item.metadata), [item.metadata]);
  const [localFocusedN, setLocalFocusedN] = useState<number | null>(null);
  const [shareOpen, setShareOpen] = useState(false);
  const [saveBlogOpen, setSaveBlogOpen] = useState(false);

  const handleFeedback = useCallback(
    (next: WorkspaceFeedback) => {
      setFeedback.mutate({ itemId: item.item_id, feedback: next });
    },
    [setFeedback, item.item_id],
  );

  // Intra-artifact citation click: when the user clicks ``[n]`` inside the
  // synthesis body, focus reference ``n`` in the panel below. No need to go
  // through the chat store — we're already inside the artifact.
  const handleBodyCitationClick = useCallback((n: number) => {
    // Re-arm by clearing first when clicking the same N consecutively; the
    // useEffect in ReferencePanel only fires when the value changes.
    setLocalFocusedN(null);
    // Defer to next tick so React processes the null first, then the new N.
    window.requestAnimationFrame(() => setLocalFocusedN(n));
  }, []);

  // «البحث التكميلي» (supplementary_search.md D23): a carried source — kept by
  // an earlier search, cited here for the first time — cites as that search's
  // «WI-n» chip in place of «[n]», and the chip still focuses card n. Every
  // other citation (and every other report: the map is empty) renders exactly
  // as before.
  const carriedSeqByN = useMemo(() => {
    const seqByItemId = new Map<string, number>();
    for (const wi of conversationWorkspace?.items ?? []) {
      if (typeof wi.wi_seq === "number") seqByItemId.set(wi.item_id, wi.wi_seq);
    }
    return carriedOriginByN(item.metadata, references, (id) => seqByItemId.get(id) ?? null);
  }, [conversationWorkspace, item.metadata, references]);
  const renderCarriedCitation = useCallback(
    (n: number) => {
      const seq = carriedSeqByN.get(n);
      return seq != null ? (
        <WiCitationChip n={n} seq={seq} onClick={handleBodyCitationClick} />
      ) : (
        <CitationMarker n={n} onClick={handleBodyCitationClick} />
      );
    },
    [carriedSeqByN, handleBodyCitationClick],
  );
  const renderCitation = carriedSeqByN.size > 0 ? renderCarriedCitation : undefined;

  // ReferencePanel takes only one focusedReferenceN. Local intra-body click
  // wins over the store value — both clear together via handleFlashDone.
  const focusedN = localFocusedN ?? focusedReferenceN ?? null;

  const handleFlashDone = useCallback(() => {
    setLocalFocusedN(null);
    onFlashDone?.();
  }, [onFlashDone]);

  // The copy button copies the synthesis body PLUS the reference list. The
  // refs render in a sibling panel (footer), not in ``content_md``, so without
  // this the user would copy [n] markers with no titles to resolve them.
  // ``appendReferencesForCopy`` (ReferencePanel) builds the «المراجع» block —
  // one ``{n}-{referenceCopyLabel}`` line each; the writer editor shares it.
  // A preview copies its visible part only (never the legacy wall line).
  // File-ref tags copy as «(القسم 7 من …)»; one with no row is dropped, as on
  // screen (aggregator_file_refs.md §4.7).
  const copyContent = useMemo(
    () => appendReferencesForCopy(visibleContent, references, fileRefs),
    [visibleContent, references, fileRefs],
  );

  return (
    <div
      className="relative flex flex-1 min-h-0 flex-col"
      // Tour anchor `wi-body` (step 2) — «هذا هو المخرج: أطول من الرد…». The
      // whole artifact surface: body + المراجع, which is exactly the contrast
      // the step is making against the chat snippet. Inert attribute.
      data-tour="wi-body"
    >
      <ArtifactPreview
        // «بحث شامل» only: a fresh scroll viewport per item, so opening a
        // child report from the bottom of the merged answer (or coming back to
        // it) starts at the top. Other items keep the shared key — unchanged.
        key={extended ? `extended-${item.item_id}` : undefined}
        content={visibleContent}
        copyContent={copyContent}
        hideToolbar
        onCitationClick={handleBodyCitationClick}
        renderCitation={renderCitation}
        renderFileRef={renderFileRef}
        wiLinks={wiLinks}
        header={
          extended ? (
            <ExtendedSynthesisLead
              data={extended}
              refCount={
                !isLoadingReferences && references.length > 0
                  ? references.length
                  : extended.ref_count
              }
            />
          ) : undefined
        }
        footer={
          <>
            {previewLocked && item.preview && (
              <WiPreviewWall preview={item.preview} contentType={item.kind} />
            )}
            {extended && (
              <ExtendedSynthesisTrail
                data={extended}
                conversationId={item.conversation_id}
              />
            )}
            <ReferencePanel
              references={references}
              layout="grid"
              // Access-tiers Phase C: source bodies no longer ride the list.
              // The panel needs the WI id to fetch ONE source on demand from
              // ``/workspace/{item_id}/references/{n}/source``; without it no
              // reveal affordance renders at all.
              itemId={item.item_id}
              focusedReferenceN={focusedN}
              onFlashDone={handleFlashDone}
              isLoading={isLoadingReferences}
              hiddenCount={previewLocked ? hiddenReferenceCount : undefined}
              paidLockedCount={paidLockedReferenceCount}
            />
            <FileRefList rows={listedFileRefs} onOpen={setOpenFileRef} />
            <AgentOutputDisclaimer />
          </>
        }
      />
      <WorkspaceItemActionBar
        floating
        copyText={copyContent}
        // «PDF» export (PDF / Word) of the same payload نسخ copies. Never
        // offered for a preview (§9.4) — nor مشاركة / حفظ كمدونة, which the
        // server would refuse with 402 anyway.
        exportTitle={previewLocked ? undefined : item.title}
        onShare={previewLocked ? undefined : () => setShareOpen(true)}
        onSaveBlog={previewLocked ? undefined : () => setSaveBlogOpen(true)}
        publishDisabledHint={isDemo ? DEMO_DISABLED_HINT : undefined}
        // Omitting `onFeedback` is what HIDES the thumbs (the bar keys the
        // pair off that prop) — the shared-column reason is on `isDemo`.
        feedback={isDemo ? undefined : item.feedback}
        onFeedback={isDemo ? undefined : handleFeedback}
        feedbackPending={setFeedback.isPending}
      />
      {!previewLocked && (
        <ShareArtifactDialog
          itemId={item.item_id}
          open={shareOpen}
          onOpenChange={setShareOpen}
        />
      )}
      <FileRefSectionDialog
        itemId={item.item_id}
        row={
          openFileRef
            ? fileRefByRef.get(canonicalFileRef(openFileRef) ?? openFileRef) ?? null
            : null
        }
        onClose={() => setOpenFileRef(null)}
      />
      {!previewLocked && (
        <SaveAsBlogDialog
          itemId={item.item_id}
          open={saveBlogOpen}
          onOpenChange={setSaveBlogOpen}
        />
      )}
    </div>
  );
}
