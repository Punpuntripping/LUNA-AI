"use client";

import { useCallback, useMemo, useState } from "react";
import { Lock, AlertTriangle } from "lucide-react";
import { DraftBar } from "@/components/workspace/DraftBar";
import { useWriterIsAsking } from "@/hooks/use-open-draft";
import { isThreadDraft } from "@/lib/contracts/draft-threads";
import { MarkdownDocEditor } from "@/components/workspace/MarkdownDocEditor";
import { ReferencePanel } from "@/components/workspace/ReferencePanel";
import { ShareArtifactDialog } from "@/components/workspace/ShareArtifactDialog";
import { SaveAsBlogDialog } from "@/components/workspace/SaveAsBlogDialog";
import { AgentOutputDisclaimer } from "@/components/workspace/AgentOutputDisclaimer";
import { WiPreviewWall } from "@/components/workspace/WiPreviewWall";
import {
  useConversationWorkspace,
  useSetWorkspaceItemFeedback,
  useUpdateWorkspaceItem,
} from "@/hooks/use-workspace";
import {
  useWorkspaceItemReferences,
  useWorkspaceItemReferencesHiddenCount,
  useWorkspaceItemReferencesPaidLockedCount,
} from "@/hooks/use-workspace-item-references";
import { ApiClientError } from "@/lib/api";
import {
  isWiPreviewLocked,
  wiPreviewVisibleContent,
} from "@/lib/contracts/wi-preview";
import { useChatStore } from "@/stores/chat-store";
import type {
  Reference,
  WorkspaceFeedback,
  WorkspaceItem,
  WriterMetadataReferenceView,
} from "@/types";

interface NoteEditorProps {
  item: WorkspaceItem;
}

function getLockedUntil(item: WorkspaceItem): number | null {
  const lockedColumn = (item as unknown as { locked_by_agent_until?: string })
    .locked_by_agent_until;
  const lockedMeta = (item.metadata as { locked_until?: string } | undefined)
    ?.locked_until;
  const candidate = lockedColumn ?? lockedMeta;
  if (!candidate) return null;
  const ts = Date.parse(candidate);
  if (!Number.isFinite(ts) || ts <= Date.now()) return null;
  return ts;
}

/**
 * Read the writer-publisher's ``metadata.references`` projection off an
 * ``agent_writing`` workspace item. The publisher writes one entry per body
 * citation with ``{n, source_wi, source_n, ref_id, domain}`` — enough to map
 * each rich Reference (fetched from ``/workspace/{id}/references``) back to
 * the source research WI it was pulled from.
 *
 * Returns ``[]`` when the field is missing, malformed, or this isn't an
 * agent_writing item — callers fall back to the un-attributed list.
 */
function readWriterMetadataRefsView(
  item: WorkspaceItem,
): WriterMetadataReferenceView[] {
  if (item.kind !== "agent_writing") return [];
  const raw = (item.metadata as { references?: unknown } | undefined)?.references;
  if (!Array.isArray(raw)) return [];
  const out: WriterMetadataReferenceView[] = [];
  for (const entry of raw) {
    if (!entry || typeof entry !== "object") continue;
    const e = entry as Record<string, unknown>;
    const n = typeof e.n === "number" ? e.n : Number(e.n);
    const sourceN = typeof e.source_n === "number" ? e.source_n : Number(e.source_n);
    if (!Number.isFinite(n) || !Number.isFinite(sourceN)) continue;
    const sourceWi =
      typeof e.source_wi === "string" && e.source_wi.length > 0
        ? e.source_wi
        : null;
    const refId = typeof e.ref_id === "string" ? e.ref_id : "";
    const domain = e.domain;
    if (
      domain !== "regulations" &&
      domain !== "cases" &&
      domain !== "compliance" &&
      domain !== "circulars" &&
      // deep_search now emits both: official principles, and the pinned
      // المادة 40 article ref that rides along with them.
      domain !== "principles" &&
      domain !== "articles"
    ) {
      continue;
    }
    out.push({
      n,
      source_wi: sourceWi,
      source_n: sourceN,
      ref_id: refId,
      domain,
    });
  }
  return out;
}

/**
 * Merge the writer-publisher's metadata view onto the rich ``Reference[]``
 * returned by the backend. Keys on ``n`` (writer body order) — that's the
 * same number both shapes use to identify a citation, so the merge is a
 * direct lookup. Refs without a matching metadata entry pass through
 * untouched, which is the correct behaviour for ``agent_search`` items.
 */
function overlayWriterAttribution(
  references: Reference[],
  view: WriterMetadataReferenceView[],
): Reference[] {
  if (view.length === 0) return references;
  const byN = new Map<number, WriterMetadataReferenceView>();
  for (const entry of view) byN.set(entry.n, entry);
  return references.map((ref) => {
    const overlay = byN.get(ref.n);
    if (!overlay) return ref;
    return {
      ...ref,
      source_wi: overlay.source_wi,
      source_n: overlay.source_n,
    };
  });
}

/**
 * Markdown editor used for ``note`` items (always editable) and
 * ``agent_writing`` items (editable when the agent lock is not held).
 *
 * Behaviour:
 * - 800 ms debounced autosave on change.
 * - When the agent holds the lock, the textarea becomes read-only and a
 *   "ريحان يحرر…" banner shows above it.
 * - Title is editable in a small input above the body for ``note`` items.
 *   For ``agent_writing`` items the title comes from the agent and is
 *   read-only here.
 * - WI preview lock (wi_preview_lock.md §1.3, §7): a free user's
 *   preview-locked draft holds only the visible part, so it is READ-ONLY for
 *   good (saving it would overwrite the hidden rest — the server answers 402),
 *   shows ``WiPreviewWall`` before المراجع, and offers no مشاركة / حفظ كمدونة /
 *   PDF. نسخ stays and copies the visible part. No ``preview`` ⇒ unchanged.
 */
export function NoteEditor({ item }: NoteEditorProps) {
  const writerIsAsking = useWriterIsAsking(item.conversation_id ?? "");
  const update = useUpdateWorkspaceItem();
  const setFeedback = useSetWorkspaceItemFeedback();
  const [conflict, setConflict] = useState<string | null>(null);
  const [shareOpen, setShareOpen] = useState(false);
  const [saveBlogOpen, setSaveBlogOpen] = useState(false);
  // Body-citation focus: clicking ``[n]`` in the preview scrolls/opens the
  // matching reference card (agent_writing only — notes have no references).
  const [focusedN, setFocusedN] = useState<number | null>(null);
  // 👍/👎 + references are agent-output features; on agent_writing only.
  const isAgentOutput = item.kind === "agent_writing";
  // The server only ever locks agent output; notes are the user's own words.
  const previewLocked = isAgentOutput && isWiPreviewLocked(item);
  // Share + save-as-blog + export: agent output that is NOT a preview (§9.4).
  const isShareable = isAgentOutput && !previewLocked;

  const lockedUntilTs = getLockedUntil(item);
  const isLocked = lockedUntilTs !== null;
  // ``note`` titles are user-editable; ``agent_writing`` titles come from the
  // agent and are read-only here.
  const titleReadOnly = item.kind !== "note";

  // Bug #1 (publisher-side fix): for ``agent_writing`` items the writer
  // publisher writes BOTH ``workspace_item_references`` rows AND a thin
  // ``metadata.references`` projection that carries the source-WI alias for
  // each citation. We fetch the rich Reference[] from the backend (same
  // endpoint as ``agent_search``) and overlay ``source_wi`` / ``source_n``
  // from the metadata blob so the panel can show provenance.
  const referenceOpts = {
    enabled: item.kind === "agent_writing",
    locked: previewLocked,
  };
  const { data: rawReferences = [], isLoading: isLoadingReferences } =
    useWorkspaceItemReferences(item.item_id, referenceOpts);
  const hiddenReferenceCount = useWorkspaceItemReferencesHiddenCount(
    item.item_id,
    referenceOpts,
  );
  const paidLockedReferenceCount = useWorkspaceItemReferencesPaidLockedCount(
    item.item_id,
    referenceOpts,
  );
  const metadataRefsView = useMemo(
    () => readWriterMetadataRefsView(item),
    [item],
  );
  const references = useMemo(
    () => overlayWriterAttribution(rawReferences, metadataRefsView),
    [rawReferences, metadataRefsView],
  );

  // «من WI-9» → open WI-9 at its own مرجع. The panel is store-agnostic (it also
  // renders anonymously on /blog/{token}), so the whole lookup lives here.
  //
  // Same query key the pane's item list already holds, so this is a cache read
  // and not a second request.
  const conversationId = item.conversation_id;
  const { data: conversationWorkspace } = useConversationWorkspace(
    conversationId ?? undefined,
  );
  const openWorkspaceItem = useChatStore((s) => s.openWorkspaceItem);
  const openWorkspaceItemAtReference = useChatStore(
    (s) => s.openWorkspaceItemAtReference,
  );
  const wiSeqToItemId = useMemo(() => {
    const map = new Map<number, string>();
    for (const wi of conversationWorkspace?.items ?? []) {
      if (typeof wi.wi_seq === "number") map.set(wi.wi_seq, wi.item_id);
    }
    return map;
  }, [conversationWorkspace]);

  // Asked at RENDER time, before the badge decides what it is. A miss is
  // ordinary — the source WI can be deleted, or belong to another conversation,
  // or the list may still be in flight — and it must degrade to plain text
  // rather than to a button that goes nowhere.
  const canOpenSourceWi = useCallback(
    (seq: number) => !!conversationId && wiSeqToItemId.has(seq),
    [conversationId, wiSeqToItemId],
  );

  const handleOpenSourceWi = useCallback(
    (seq: number, sourceN: number | null) => {
      if (!conversationId) return;
      const targetId = wiSeqToItemId.get(seq);
      if (!targetId) return;
      // Landing on the exact citation is the point — the reader asked "where did
      // this come from?", not "which file did this come from?".
      if (sourceN == null) {
        openWorkspaceItem(conversationId, targetId);
      } else {
        openWorkspaceItemAtReference(conversationId, targetId, sourceN);
      }
    },
    [
      conversationId,
      wiSeqToItemId,
      openWorkspaceItem,
      openWorkspaceItemAtReference,
    ],
  );

  const handleSave = async (patch: { title?: string; content_md?: string }) => {
    const updated = await update.mutateAsync({
      itemId: item.item_id,
      data: patch,
    });
    // Clear any stale conflict banner once a save lands cleanly.
    setConflict(null);
    return updated;
  };

  const handleSaveError = (err: unknown) => {
    if (err instanceof ApiClientError && err.status === 409) {
      setConflict(err.message || "ريحان يحرر هذا الملف الآن، حاول مجدداً");
    } else if (
      err instanceof ApiClientError &&
      err.code === "WI_PREVIEW_LOCKED" &&
      err.message
    ) {
      // Unreachable from this UI (a preview is read-only) — but if the lock
      // landed between render and save, show the server's Arabic reason.
      setConflict(err.message);
    }
  };

  // A draft of a thread: the pane's header has its title, this bar the rest.
  const isDraft = isThreadDraft(item) && !!item.conversation_id;

  const headerSlot = (
    <>
      {isDraft && <DraftBar conversationId={item.conversation_id as string} />}
      {isLocked && (
        <div className="flex items-center gap-2 border-b bg-warning px-4 py-2 text-xs text-warning-fg">
          <Lock className="h-3.5 w-3.5" />
          <span>ريحان يحرر هذا الملف الآن…</span>
        </div>
      )}
      {conflict && !isLocked && (
        <div className="flex items-center justify-between gap-2 border-b bg-destructive/10 px-4 py-2 text-xs text-destructive">
          <span className="inline-flex items-center gap-2">
            <AlertTriangle className="h-3.5 w-3.5" />
            {conflict}
          </span>
          <button
            onClick={() => setConflict(null)}
            className="text-xs underline hover:opacity-80"
          >
            إخفاء
          </button>
        </div>
      )}
    </>
  );

  // Intra-body citation click: re-arm by clearing first so ReferencePanel's
  // effect re-fires when the same [n] is clicked twice in a row (mirrors
  // AgentSearchViewer).
  const handleBodyCitationClick = useCallback((n: number) => {
    setFocusedN(null);
    window.requestAnimationFrame(() => setFocusedN(n));
  }, []);

  const handleFeedback = useCallback(
    (next: WorkspaceFeedback) => {
      setFeedback.mutate({ itemId: item.item_id, feedback: next });
    },
    [setFeedback, item.item_id],
  );

  const footerSlot = isAgentOutput ? (
    <>
      {previewLocked && item.preview && (
        <WiPreviewWall preview={item.preview} contentType={item.kind} />
      )}
      <ReferencePanel
        references={references}
        layout="grid"
        // Access-tiers Phase C: the metered source reveal is scoped to the WI
        // that owns the reference rows. The writer publisher writes
        // ``workspace_item_references`` for the agent_writing item too, so the
        // panel asks about THIS item, not the research WI the ref came from.
        itemId={item.item_id}
        isLoading={isLoadingReferences}
        focusedReferenceN={focusedN}
        onFlashDone={() => setFocusedN(null)}
        onOpenSourceWi={handleOpenSourceWi}
        canOpenSourceWi={canOpenSourceWi}
        hiddenCount={previewLocked ? hiddenReferenceCount : undefined}
        paidLockedCount={paidLockedReferenceCount}
      />
      <AgentOutputDisclaimer />
    </>
  ) : null;

  return (
    <>
      <MarkdownDocEditor
        key={item.item_id}
        docId={item.item_id}
        initialTitle={item.title}
        // A preview renders (and copies) its visible part — never the legacy
        // wall line the server appends for old builds.
        initialContent={wiPreviewVisibleContent(item)}
        updatedAt={item.updated_at}
        onSave={handleSave}
        onSaveError={handleSaveError}
        // ``readOnly`` suspends autosave entirely (MarkdownDocEditor: no
        // keystroke can schedule a save, and a queued one is dropped, never
        // sent) — so a preview can never PATCH the visible part over the whole.
        readOnly={isLocked || previewLocked}
        // «التغييرات تُحفظ تلقائياً» would be false on a preview.
        hideSaveStatus={previewLocked}
        titleReadOnly={titleReadOnly}
        titlePlaceholder="عنوان الملاحظة..."
        bodyPlaceholder={
          item.kind === "note" ? "اكتب ملاحظاتك هنا..." : "محتوى المسودة..."
        }
        hideTitle={isDraft}
        hideActionBarOnPhone={writerIsAsking}
        headerSlot={headerSlot}
        footerSlot={footerSlot}
        onShare={isShareable ? () => setShareOpen(true) : undefined}
        onSaveBlog={isShareable ? () => setSaveBlogOpen(true) : undefined}
        feedback={isAgentOutput ? item.feedback : undefined}
        onFeedback={isAgentOutput ? handleFeedback : undefined}
        feedbackPending={setFeedback.isPending}
        onBodyCitationClick={isAgentOutput ? handleBodyCitationClick : undefined}
        // agent_writing only: نسخ appends «المراجع» (notes have none). On a
        // preview that is the server-filtered list (visible part's sources).
        copyReferences={isAgentOutput ? references : undefined}
        // agent_writing only: «PDF» export (PDF / Word) of the same payload —
        // never for a preview.
        exportable={isShareable}
      />
      {isShareable && (
        <ShareArtifactDialog
          itemId={item.item_id}
          open={shareOpen}
          onOpenChange={setShareOpen}
        />
      )}
      {isShareable && (
        <SaveAsBlogDialog
          itemId={item.item_id}
          open={saveBlogOpen}
          onOpenChange={setSaveBlogOpen}
        />
      )}
    </>
  );
}
