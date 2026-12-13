import { FlashList, type FlashListRef } from "@shopify/flash-list";
import { router } from "expo-router";
import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode, type RefObject } from "react";
import { ActivityIndicator, Keyboard, Pressable, StyleSheet, View } from "react-native";

import {
  appendReferencesForCopy,
  isWiPreviewLocked,
  parseExtendedSynthesis,
  wiPreviewVisibleContent,
  type ExtendedSynthesis,
  type FileRefRow,
  type Reference,
  type WorkspaceFeedback,
  type WorkspaceItem,
} from "@contracts";

import { errorMessage } from "@/api/errors";
import { useArtifactInfo } from "@/chat/use-workspace-lookup";
import { AppText } from "@/components/AppText";
import { FileRefList, FileRefSectionSheet, useReportFileRefs } from "@/components/file-refs";
import { FileRefRenderProvider, Markdown } from "@/components/markdown/Markdown";
import { chunkMarkdown } from "@/components/source/chunk-markdown";
import { SourceSheet } from "@/components/source/SourceSheet";
import { workspaceItemHref } from "@/components/workspace/hrefs";
import { WiPreviewFade, WiPreviewHiddenRefs, WiPreviewWall } from "@/components/workspace/WiPreviewWall";
import { lockedRefCount, previewAccess } from "@/components/workspace/workspace-model";
import { libraryFileHref } from "@/files/hrefs";
import { carriedOriginByN } from "@/lib/carried-citations";
import { formatDateTime } from "@/lib/format";
import type { WiLinks } from "@/lib/markdown/wi-aliases";
import { useTheme } from "@/theme/ThemeProvider";

import { barSpec, DEMO_DISABLED_HINT, type AgentOutputKind } from "./action-bar";
import { ActionChip } from "./ActionChip";
import { AgentOutputDisclaimer } from "./Disclaimer";
import { DraftEditor } from "./DraftEditor";
import { ExtendedSynthesisLead, ExtendedSynthesisTrail } from "./ExtendedSynthesis";
import { hasTrail, leadRefCount } from "./extended-synthesis-model";
import { PaidLockedReferences } from "./PaidLockedReferences";
import { PublishSheet, type PublishFlow } from "./PublishSheet";
import { ReferenceCard } from "./ReferenceCard";
import { isAgentLocked, useReferences, useWorkspaceItem } from "./use-artifact";
import { useDraft, useSetFeedback } from "./use-output-actions";
import { ACTION_BAR_SPACE, WorkspaceItemActionBar, type ManageActions } from "./WorkspaceItemActionBar";

type Row =
  /** «بحث شامل» only: chip + meta line, «نقاط القوة والضعف», «الجواب». */
  | { kind: "ext-lead"; key: string; refCount: number | null }
  /** `fade`: the last block of a preview-locked body (the wall follows). */
  | { kind: "md"; key: string; text: string; fade: boolean }
  | { kind: "wall"; key: string }
  /** «بحث شامل» only: what was settled, the gaps, angles left out, the reports. */
  | { kind: "ext-trail"; key: string }
  | { kind: "refs-heading"; key: string }
  | { kind: "refs-state"; key: string }
  | { kind: "ref"; key: string; reference: Reference }
  | { kind: "refs-hidden"; key: string; count: number }
  /** Paid-only sources (free / marketing plan): the list is empty, `count` sources stand behind the item. */
  | { kind: "refs-paid-locked"; key: string; count: number }
  /** «من مستنداتك»: the parts of the user's files the body cites (`[F3·S7]`). */
  | { kind: "file-refs"; key: string }
  | { kind: "disclaimer"; key: string };

/** `[n]` in a body whose sources are paid-only: the web's marker keeps its
 *  full chip look (it has a click handler) and a click finds no reference card
 *  to focus — nothing happens. Same here: the look, no reader. */
const LOCKED_SOURCE_PRESS = (): void => undefined;

/** Scroll position to come back to: the first visible row + how far into it. */
export interface ScrollAnchor {
  index: number;
  delta: number;
}

export interface ArtifactBodyProps {
  itemId: string;
  bottomInset: number;
  /** The shared demo conversation: 👍/👎 hidden, مشاركة / حفظ كمدونة disabled. */
  isDemo: boolean;
  /** Where to start (the user is back from another screen); read on mount only. */
  restore?: ScrollAnchor | null;
  /** Called with the current scroll anchor right before another screen is
   *  pushed — a child report, a file in «الملفات», the plans, or an exit of
   *  the source sheet (the sheet hides while it is up and comes back —
   *  ArtifactSheet). A source itself opens in a popup: nothing leaves. */
  onLeave: (anchor: ScrollAnchor | null) => void;
  /** Workspace screen only: the bar's «المزيد» (إخفاء/إظهار · حذف). The
   *  chat's sheet passes none. */
  manage?: ManageActions;
}

function isAgentKind(kind: WorkspaceItem["kind"]): kind is AgentOutputKind {
  return kind === "agent_search" || kind === "agent_writing";
}

/**
 * The viewer inside the sheet. `agent_search` / `agent_writing`: markdown body
 * with tappable `[n]` → SourceSheet (the reader in a popup over the report,
 * owner 2026-11-29), the reference cards (free list), the legal
 * disclaimer, and the floating action bar (WorkspaceItemActionBar — the web's
 * one standard). Anything else (never auto-opened, but reachable) renders its
 * markdown with a نسخ-only bar (web: convo_context / references).
 *
 * WI preview lock (the server sent `preview`): only the visible part, faded
 * into WiPreviewWall, read-only (no معاينة/تحرير, مشاركة, حفظ كمدونة or PDF —
 * نسخ copies the visible part); «المراجع» lists what the server returned plus
 * «وN مصادر أخرى في الجزء المقفل».
 *
 * «بحث شامل» (`metadata.subtype === "extended_synthesis"`, web
 * AgentSearchViewer): the same body, references and bar, plus its own
 * sections — ExtendedSynthesisLead above the body, ExtendedSynthesisTrail
 * after it (after the wall on a preview); a child report opens its own
 * `/workspace/item/<id>` (the sheet hides and comes back).
 *
 * Paid-only sources (free / marketing plan, web ReferencePanel): «المراجع»
 * becomes PaidLockedReferences and the body's `[n]` open nothing — the web's
 * keep the chip look and focus a reference card that is not there.
 *
 * «من مستنداتك» (`agent_search` only, web AgentSearchViewer): the body's
 * `[F3·S7]` / `[F3]` tags render as FileRefChip, the cited parts are listed
 * after «المراجع» (FileRefList), both open FileRefSectionSheet; نسخ / PDF
 * carry them as text (`appendReferencesForCopy`).
 */
export function ArtifactBody({ itemId, bottomInset, isDemo, restore = null, onLeave, manage }: ArtifactBodyProps) {
  const { colours } = useTheme();
  const item = useWorkspaceItem(itemId);

  if (item.isPending) {
    return (
      <View style={styles.centre}>
        <ActivityIndicator color={colours.primary} />
        <AppText variant="sm" tone="muted">
          جارٍ تحميل العنصر…
        </AppText>
      </View>
    );
  }
  if (item.isError || !item.data) {
    return (
      <View style={styles.centre}>
        <AppText variant="base" weight={600}>
          تعذّر تحميل العنصر
        </AppText>
        <AppText variant="sm" tone="muted" align="center">
          {errorMessage(item.error)}
        </AppText>
        <ActionChip label="إعادة المحاولة" onPress={() => void item.refetch()} />
      </View>
    );
  }

  const data = item.data;
  const common = { bottomInset, restore, onLeave, manage };
  if (data.kind === "agent_writing") return <WritingOutput key={data.item_id} item={data} isDemo={isDemo} {...common} />;
  if (isAgentKind(data.kind)) return <SearchOutput key={data.item_id} item={data} isDemo={isDemo} {...common} />;
  return <PlainOutput item={data} {...common} />;
}

interface OutputProps {
  item: WorkspaceItem;
  isDemo: boolean;
  bottomInset: number;
  restore: ScrollAnchor | null;
  onLeave: (anchor: ScrollAnchor | null) => void;
  manage?: ManageActions;
}

/** References + source sheet + publish sheet + 👍/👎 — what both agent
 *  outputs share. `listRef`: the host's list, for the anchor saved before an
 *  exit of the source sheet pushes another screen. */
function useAgentOutput(
  item: WorkspaceItem,
  isDemo: boolean,
  onLeave: (a: ScrollAnchor | null) => void,
  listRef: RefObject<FlashListRef<Row> | null>,
) {
  const access = previewAccess(item);
  const refs = useReferences(item.item_id, true);
  const references = useMemo(() => refs.data?.references ?? [], [refs.data]);
  const hiddenCount = lockedRefCount(item, refs.data?.hidden_count);
  const paidLockedCount = positiveCount(refs.data?.paid_locked_count);
  // Sources are open on every plan (owner 2026-12-03); only a server that still
  // withholds the list (empty + `paid_locked_count`) locks `[n]`.
  const { isPending, isError, refetch } = refs;
  const refsState = useMemo<RefsState>(
    () => ({
      list: references,
      hiddenCount,
      paidLockedCount,
      sourcesLocked: !isPending && !isError && references.length === 0 && paidLockedCount > 0,
      pending: isPending,
      error: isError,
      retry: () => void refetch(),
    }),
    [references, hiddenCount, paidLockedCount, isPending, isError, refetch],
  );
  // The lock flipped while open (upgraded, or the plan ended): the server now
  // lists a different set of sources — ask again.
  const lastLocked = useRef(access.locked);
  useEffect(() => {
    if (lastLocked.current === access.locked) return;
    lastLocked.current = access.locked;
    void refetch();
  }, [access.locked, refetch]);
  const setFeedback = useSetFeedback();
  const [publish, setPublish] = useState<PublishFlow | null>(null);
  const spec = barSpec(item.kind as AgentOutputKind, isDemo, access.locked);

  // `[n]` / «عرض المصدر»: the reader in a popup over the report (owner
  // 2026-11-29) — the report stays mounted at its scroll underneath. The
  // `/source` route stays for the chat's `[n]`, deep links and push.
  const [sourceN, setSourceN] = useState<number | null>(null);
  const openSource = useCallback((n: number) => {
    // From under the draft editor (taps persist): the sheet's keyboard
    // avoidance would push its pinned title off the top.
    Keyboard.dismiss();
    setSourceN(n);
  }, []);
  const closeSource = useCallback(() => setSourceN(null), []);
  // Its exits (the plans, the in-app browser) run once it has closed and
  // settled: save where the list is first, as before a child report.
  const leaveFromSource = useCallback(
    (go: () => void) => {
      onLeave(readAnchor(listRef.current));
      go();
    },
    [onLeave, listRef],
  );
  const sourceSheet = (
    <SourceSheet itemId={item.item_id} n={sourceN} onClose={closeSource} onNavigate={leaveFromSource} />
  );
  // «بحث شامل»'s child reports: another item, on its own screen.
  const openItem = useCallback(
    (itemId: string, anchor: ScrollAnchor | null) => {
      onLeave(anchor);
      router.push(workspaceItemHref(itemId));
    },
    [onLeave],
  );

  // Omitting a handler is what hides its control (the bar keys off it): no
  // `onFeedback` → no thumbs; no `onShare` / `onSaveBlog` / `exportTitle` on
  // a preview-locked item.
  const barProps = {
    onShare: spec.publish ? () => setPublish("share") : undefined,
    onSaveBlog: spec.publish ? () => setPublish("saveBlog") : undefined,
    publishDisabledHint: spec.publishDisabled ? DEMO_DISABLED_HINT : undefined,
    exportTitle: spec.export ? item.title : undefined,
    feedback: spec.feedback ? item.feedback : undefined,
    onFeedback: spec.feedback
      ? (next: WorkspaceFeedback) => setFeedback.mutate({ itemId: item.item_id, feedback: next })
      : undefined,
    feedbackPending: setFeedback.isPending,
  };

  // Never offered on a preview-locked item. One already open when the lock
  // arrives (the server's 402) stays until closed, to show its Arabic message.
  const publishSheet =
    spec.publish || publish !== null ? (
      <PublishSheet itemId={item.item_id} flow={publish} onClose={() => setPublish(null)} onNavigate={leaveFromSource} />
    ) : null;
  return { refsState, references, openSource, openItem, barProps, publishSheet, sourceSheet, previewLocked: access.locked };
}

/**
 * «البحث التكميلي» (supplementary_search.md §8.3, D20, D23), web
 * AgentSearchViewer — both from the conversation's own cards, the list the
 * chat already keeps (a cache read):
 * - `resolveWi`: «WI-1» in the body → that card's id. Not the report's own
 *   alias (a link to the card already open goes nowhere), and not a card the
 *   conversation no longer has: those stay text. Undefined when there is none.
 * - `citationWiSeq`: a carried source's `[n]` → the «WI-seq» of the report it
 *   came from. Undefined for every other report: they render as before.
 * Both stay undefined until the list has loaded (`null`).
 */
function useSupplementaryLinks(item: WorkspaceItem, references: Reference[]) {
  const cards = useArtifactInfo(item.conversation_id ?? undefined, !!item.conversation_id);
  const resolveWi = useMemo(() => {
    const itemIdBySeq = new Map<number, string>();
    for (const [id, card] of cards ?? []) if (card.wiSeq !== null && id !== item.item_id) itemIdBySeq.set(card.wiSeq, id);
    return itemIdBySeq.size > 0 ? (seq: number) => itemIdBySeq.get(seq) ?? null : undefined;
  }, [cards, item.item_id]);
  const citationWiSeq = useMemo(() => {
    const seqByN = carriedOriginByN(item.metadata, references, (id) => cards?.get(id)?.wiSeq ?? null);
    return seqByN.size > 0 ? (n: number) => seqByN.get(n) ?? null : undefined;
  }, [cards, item.metadata, references]);
  return { resolveWi, citationWiSeq };
}

function SearchOutput({ item, isDemo, bottomInset, restore, onLeave, manage }: OutputProps) {
  const listRef = useRef<FlashListRef<Row>>(null);
  const { refsState, references, openSource, openItem, barProps, publishSheet, sourceSheet, previewLocked } =
    useAgentOutput(item, isDemo, onLeave, listRef);
  const content = wiPreviewVisibleContent(item);
  // null for every subtype but «بحث شامل» — those render exactly as before.
  const extended = useMemo(() => parseExtendedSynthesis(item.metadata), [item.metadata]);
  // «من مستنداتك»: chips in the body, the list after «المراجع», one sheet.
  const fileRefs = useReportFileRefs(item.item_id, { locked: previewLocked, content });
  // «البحث التكميلي»: «WI-1» in the body → that card; a carried source's [n] → «WI-1».
  const supplementary = useSupplementaryLinks(item, references);
  // نسخ (and PDF / Word) copy the body PLUS «المراجع» (the [n] markers resolve
  // in the paste), each file tag spelled out (web AgentSearchViewer).
  const copyText = useMemo(
    () => appendReferencesForCopy(content, references, fileRefs.rows),
    [content, references, fileRefs.rows],
  );
  // «افتح الملف» in the sheet → the file in «الملفات», with where the list was
  // (the artifact sheet hides while it is up and comes back, like a child report).
  const openFile = useCallback(
    (filesItemId: string) => {
      onLeave(readAnchor(listRef.current));
      router.push(libraryFileHref(filesItemId));
    },
    [onLeave],
  );

  return (
    <View style={styles.root}>
      <FileRefRenderProvider renderFileRef={fileRefs.renderFileRef}>
        <PreviewList
          listRef={listRef}
          content={content}
          refs={refsState}
          locked={previewLocked}
          bottomInset={bottomInset}
          restore={restore}
          onOpenSource={openSource}
          onLeave={onLeave}
          extended={extended}
          conversationId={item.conversation_id}
          onOpenItem={openItem}
          fileRefs={fileRefs.listed}
          onOpenFileRef={fileRefs.open}
          resolveWi={supplementary.resolveWi}
          citationWiSeq={supplementary.citationWiSeq}
        />
      </FileRefRenderProvider>
      <WorkspaceItemActionBar copyText={copyText} bottomInset={bottomInset} manage={manage} {...barProps} />
      {publishSheet}
      {sourceSheet}
      <FileRefSectionSheet itemId={item.item_id} row={fileRefs.openRow} onClose={fileRefs.close} onOpenFile={openFile} />
    </View>
  );
}

function WritingOutput({ item, isDemo, bottomInset, restore, onLeave, manage }: OutputProps) {
  const { colours } = useTheme();
  const listRef = useRef<FlashListRef<Row>>(null);
  const { refsState, references, openSource, barProps, publishSheet, sourceSheet, previewLocked } = useAgentOutput(
    item,
    isDemo,
    onLeave,
    listRef,
  );
  const locked = isAgentLocked(item);
  const draft = useDraft(item, locked, previewLocked);
  // Preview-locked: the visible part, read as a document (no معاينة/تحرير).
  const content = previewLocked ? wiPreviewVisibleContent(item) : draft.content;
  const mode = previewLocked ? "preview" : draft.mode;
  // LIVE content (not the last saved body), so an edit copies at once.
  const copyText = useMemo(() => appendReferencesForCopy(content, references), [content, references]);

  return (
    <View style={styles.root}>
      {locked ? (
        <View style={[styles.banner, { backgroundColor: colours.warningBg }]} accessibilityRole="alert">
          <AppText variant="sm" weight={600} style={{ color: colours.warningFg }}>
            ريحان يحرر هذا الملف الآن…
          </AppText>
        </View>
      ) : draft.conflict ? (
        <View style={[styles.banner, styles.bannerRow, { backgroundColor: colours.errorBg }]} accessibilityRole="alert">
          <AppText variant="sm" style={[styles.flex, { color: colours.errorFg }]}>
            {draft.conflict}
          </AppText>
          <Pressable accessibilityRole="button" accessibilityLabel="إخفاء" onPress={draft.clearConflict} style={styles.bannerAction}>
            <AppText variant="sm" weight={600} style={{ color: colours.errorFg, textDecorationLine: "underline" }}>
              إخفاء
            </AppText>
          </Pressable>
        </View>
      ) : null}
      <SaveStatus saving={draft.saving} savedAt={draft.savedAt} updatedAt={item.updated_at} readOnly={previewLocked} />

      {mode === "edit" ? (
        <DraftEditor
          value={draft.content}
          onChangeText={draft.setContent}
          readOnly={locked}
          bottomInset={bottomInset}
          footer={
            <ReferencesFooter refs={refsState} onOpenSource={openSource} onLeave={() => onLeave(null)} />
          }
        />
      ) : (
        <PreviewList
          listRef={listRef}
          content={content}
          refs={refsState}
          locked={previewLocked}
          bottomInset={bottomInset}
          restore={restore}
          onOpenSource={openSource}
          onLeave={onLeave}
        />
      )}

      <WorkspaceItemActionBar
        copyText={copyText}
        mode={previewLocked ? undefined : draft.mode}
        onModeChange={previewLocked ? undefined : draft.setMode}
        editDisabled={locked}
        bottomInset={bottomInset}
        manage={manage}
        {...barProps}
      />
      {publishSheet}
      {sourceSheet}
    </View>
  );
}

/** Non-agent items (reachable, never auto-opened): markdown + نسخ only. */
function PlainOutput({ item, bottomInset, restore, manage }: Omit<OutputProps, "isDemo">) {
  const content = wiPreviewVisibleContent(item);
  const listRef = useRef<FlashListRef<Row>>(null);
  return (
    <View style={styles.root}>
      <PreviewList
        listRef={listRef}
        content={content}
        refs={null}
        locked={isWiPreviewLocked(item)}
        bottomInset={bottomInset}
        restore={restore}
      />
      <WorkspaceItemActionBar copyText={content} bottomInset={bottomInset} manage={manage} />
    </View>
  );
}

/** «جارٍ الحفظ» / «تم الحفظ تلقائياً» / «التغييرات تُحفظ تلقائياً» + «آخر تحديث».
 *  `readOnly` (preview-locked — nothing is ever saved): «آخر تحديث» only. */
function SaveStatus({
  saving,
  savedAt,
  updatedAt,
  readOnly = false,
}: {
  saving: boolean;
  savedAt: number | null;
  updatedAt: string;
  readOnly?: boolean;
}) {
  const { colours } = useTheme();
  const updated = formatDateTime(updatedAt);
  if (readOnly && !updated) return null;
  return (
    <View style={[styles.status, { borderBottomColor: colours.border }]}>
      {readOnly ? null : (
        <View style={styles.statusStart}>
          {saving ? <ActivityIndicator size="small" color={colours.textMuted} /> : null}
          <AppText variant="xs" tone="muted">
            {saving ? "جارٍ الحفظ" : savedAt ? "تم الحفظ تلقائياً" : "التغييرات تُحفظ تلقائياً"}
          </AppText>
        </View>
      )}
      {updated ? (
        <AppText variant="xs" tone="muted" style={styles.shrink}>
          آخر تحديث: {updated}
        </AppText>
      ) : null}
    </View>
  );
}

interface RefsState {
  list: Reference[];
  /** Sources only the hidden part of a preview-locked item cites (0 otherwise). */
  hiddenCount: number;
  /** Paid-only sources: the server sends an empty list and this count (0 otherwise). */
  paidLockedCount: number;
  /** Sources are paid-only here (the list came back withheld; before it is in,
   *  `/auth/me` says so): the body's `[n]` open no reader. */
  sourcesLocked: boolean;
  pending: boolean;
  error: boolean;
  retry: () => void;
}

/** A server count: a positive integer, else 0. */
function positiveCount(n: number | undefined): number {
  return typeof n === "number" && Number.isFinite(n) && n > 0 ? Math.floor(n) : 0;
}

/** What a row needs beyond itself. */
interface RowCtx {
  refs: RefsState | null;
  /** `[n]` / «عرض المصدر» → the source sheet. */
  onOpenSource?: (n: number) => void;
  /** Another screen is about to be pushed over the sheet (the plans, from
   *  PaidLockedReferences): save where the list is. */
  onLeave?: () => void;
  /** «بحث شامل»: the parsed metadata, its conversation, and a child report → its item. */
  extended?: ExtendedSynthesis | null;
  conversationId?: string | null;
  onOpenItem?: (itemId: string) => void;
  /** «من مستنداتك»: the listed rows, and a line → its sheet. */
  fileRefs?: FileRefRow[];
  onOpenFileRef?: (ref: string) => void;
  /** «البحث التكميلي»: «WI-1» in the body → that card; a carried `[n]` → «WI-1». */
  wiLinks?: WiLinks;
  citationWiSeq?: (n: number) => number | null;
}

/** المراجع + disclaimer as plain views (under the editor). */
function ReferencesFooter({
  refs,
  onOpenSource,
  onLeave,
}: {
  refs: RefsState;
  onOpenSource: (n: number) => void;
  onLeave: () => void;
}) {
  const rows = buildRows("", refs);
  const ctx: RowCtx = { refs, onOpenSource, onLeave };
  return (
    <View>
      {rows.map((row) => (
        <View key={row.key}>{renderRow(row, ctx)}</View>
      ))}
    </View>
  );
}

/** `locked` (preview-locked): the last block fades and the wall follows it,
 *  before «المراجع»; the hidden-sources line closes the list once it loaded.
 *  `extended` («بحث شامل»): its lead first, its trail after the body / wall.
 *  `fileRefCount` > 0: «من مستنداتك» after «المراجع», before the disclaimer. */
function buildRows(
  content: string,
  refs: RefsState | null,
  locked = false,
  extended: ExtendedSynthesis | null = null,
  fileRefCount = 0,
): Row[] {
  const out: Row[] = [];
  if (extended) {
    const refCount = leadRefCount({ pending: refs?.pending ?? false, count: refs?.list.length ?? 0 }, extended.ref_count);
    out.push({ kind: "ext-lead", key: "ext-lead", refCount });
  }
  const chunks = chunkMarkdown(content);
  chunks.forEach((text, i) => out.push({ kind: "md", key: `md${i}`, text, fade: locked && i === chunks.length - 1 }));
  if (locked) out.push({ kind: "wall", key: "wall" });
  if (extended && hasTrail(extended)) out.push({ kind: "ext-trail", key: "ext-trail" });
  if (!refs) return out;
  const settled = !refs.pending && !refs.error;
  // Web ReferencePanel: paid-only sources replace «المراجع» altogether.
  const paidLocked = settled && refs.list.length === 0 ? refs.paidLockedCount : 0;
  const hidden = settled && paidLocked === 0 ? refs.hiddenCount : 0;
  if (paidLocked > 0) {
    out.push({ kind: "refs-paid-locked", key: "refs-paid-locked", count: paidLocked });
  } else {
    if (!settled || refs.list.length > 0 || hidden > 0) out.push({ kind: "refs-heading", key: "refs-heading" });
    if (!settled) out.push({ kind: "refs-state", key: "refs-state" });
    for (const r of [...refs.list].sort((a, b) => a.n - b.n)) out.push({ kind: "ref", key: `ref${r.n}`, reference: r });
    if (hidden > 0) out.push({ kind: "refs-hidden", key: "refs-hidden", count: hidden });
  }
  if (fileRefCount > 0) out.push({ kind: "file-refs", key: "file-refs" });
  out.push({ kind: "disclaimer", key: "disclaimer" });
  return out;
}

function renderRow(row: Row, ctx: RowCtx): ReactNode {
  const { refs, onOpenSource } = ctx;
  switch (row.kind) {
    case "ext-lead":
      return ctx.extended ? <ExtendedSynthesisLead data={ctx.extended} refCount={row.refCount} /> : null;
    case "ext-trail":
      return ctx.extended ? (
        <ExtendedSynthesisTrail
          data={ctx.extended}
          conversationId={ctx.conversationId ?? null}
          onOpenReport={(itemId) => ctx.onOpenItem?.(itemId)}
        />
      ) : null;
    case "md":
      // `[F3·S7]` tags draw through the nearest FileRefRenderProvider
      // (SearchOutput's chips); without one they stay their text.
      return (
        <View style={styles.block}>
          <Markdown
            content={row.text}
            variant="reader"
            onCitationPress={refs?.sourcesLocked ? LOCKED_SOURCE_PRESS : onOpenSource}
            wiLinks={ctx.wiLinks}
            citationWiSeq={ctx.citationWiSeq}
          />
          {row.fade ? <WiPreviewFade /> : null}
        </View>
      );
    case "refs-paid-locked":
      return <PaidLockedReferences count={row.count} onBeforeOpen={ctx.onLeave} />;
    case "file-refs":
      return ctx.fileRefs && ctx.onOpenFileRef ? <FileRefList rows={ctx.fileRefs} onOpen={ctx.onOpenFileRef} /> : null;
    case "wall":
      return (
        <View style={styles.block}>
          <WiPreviewWall />
        </View>
      );
    case "refs-hidden":
      return <WiPreviewHiddenRefs count={row.count} />;
    case "refs-heading":
      return (
        <AppText variant="lg" weight={600} accessibilityRole="header" style={styles.refsHeading}>
          المراجع
        </AppText>
      );
    case "refs-state":
      return <RefsStatus refs={refs} />;
    case "ref":
      return (
        <View style={styles.block}>
          <ReferenceCard reference={row.reference} onViewSource={() => onOpenSource?.(row.reference.n)} />
        </View>
      );
    case "disclaimer":
      return <AgentOutputDisclaimer />;
  }
}

function RefsStatus({ refs }: { refs: RefsState | null }) {
  const { colours } = useTheme();
  if (refs?.error) {
    return (
      <View style={styles.inlineState}>
        <AppText variant="sm" tone="muted">
          تعذّر تحميل المراجع
        </AppText>
        <ActionChip label="إعادة المحاولة" variant="ghost" onPress={refs.retry} />
      </View>
    );
  }
  return (
    <View style={styles.inlineState}>
      <ActivityIndicator size="small" color={colours.primary} />
      <AppText variant="sm" tone="muted">
        جارٍ تحميل المراجع…
      </AppText>
    </View>
  );
}

interface PreviewListProps {
  /** The list's handle — owned by the host, which may read the scroll anchor
   *  itself (a sheet it mounts pushes a screen: SearchOutput's file sheet). */
  listRef: RefObject<FlashListRef<Row> | null>;
  content: string;
  /** `null` = not an agent output (no المراجع / disclaimer / `[n]`). */
  refs: RefsState | null;
  /** Preview-locked: fade + WiPreviewWall after `content` (the visible part). */
  locked?: boolean;
  bottomInset: number;
  restore: ScrollAnchor | null;
  /** `[n]` / «عرض المصدر» → the source sheet (over the list: nothing to save). */
  onOpenSource?: (n: number) => void;
  /** A row is about to push another screen (the plans): where the list was. */
  onLeave?: (anchor: ScrollAnchor | null) => void;
  /** «بحث شامل»'s sections (null for every other item). */
  extended?: ExtendedSynthesis | null;
  conversationId?: string | null;
  /** A child report → its item, with where the list was. */
  onOpenItem?: (itemId: string, anchor: ScrollAnchor | null) => void;
  /** «من مستنداتك» rows to list (none / empty: no list), and a line → its sheet. */
  fileRefs?: FileRefRow[];
  onOpenFileRef?: (ref: string) => void;
  /** «البحث التكميلي»: «WI-1» → that card's id (opened through `onOpenItem`). */
  resolveWi?: (seq: number) => string | null;
  /** A carried source's `[n]` → the «WI-seq» it came from. */
  citationWiSeq?: (n: number) => number | null;
}

/** Back from another screen, the restore re-applies while the content is still
 *  being measured, until it stops growing for this long (or the user drags)… */
const RESTORE_SETTLE_MS = 600;
/** …and never for longer than this. */
const RESTORE_MAX_MS = 2_500;

/** The rendered read: markdown blocks + المراجع + disclaimer in one FlashList
 *  (long drafts stay smooth), padded so its end clears the action bar. */
function PreviewList({
  listRef,
  content,
  refs,
  locked = false,
  bottomInset,
  restore,
  onOpenSource,
  onLeave,
  extended = null,
  conversationId = null,
  onOpenItem,
  fileRefs,
  onOpenFileRef,
  resolveWi,
  citationWiSeq,
}: PreviewListProps) {
  // Mount-time value only: a later prop change must not re-scroll the list.
  const [initialAnchor] = useState(restore);
  const fileRefCount = fileRefs?.length ?? 0;
  const rows = useMemo(
    () => buildRows(content, refs, locked, extended, fileRefCount),
    [content, refs, locked, extended, fileRefCount],
  );
  const rowCount = rows.length;
  // The tail rows swap wholesale — «المراجع» locked ↔ the full list (a plan
  // change), «من مستنداتك» appearing once its rows load. FlashList 2.0.x kept
  // stale positions for them and drew them over the body (owner screenshot
  // 2026-12-03), so a swap rebuilds the list instead of patching it.
  const paidLockedTail = !!refs && !refs.pending && !refs.error && refs.list.length === 0 && refs.paidLockedCount > 0;
  const listKey = `${paidLockedTail ? "refs-locked" : "refs"}:${fileRefCount > 0 ? "files" : "nofiles"}`;

  const ctx = useMemo<RowCtx>(
    () => ({
      refs,
      onOpenSource,
      onLeave: onLeave ? () => onLeave(readAnchor(listRef.current)) : undefined,
      extended,
      conversationId,
      onOpenItem: onOpenItem ? (itemId: string) => onOpenItem(itemId, readAnchor(listRef.current)) : undefined,
      fileRefs,
      onOpenFileRef,
      // A card opens on its own screen, as «بحث شامل»'s child reports do.
      wiLinks:
        resolveWi && onOpenItem
          ? { resolve: resolveWi, open: (itemId: string) => onOpenItem(itemId, readAnchor(listRef.current)) }
          : undefined,
      citationWiSeq,
    }),
    [
      listRef,
      refs,
      onOpenSource,
      onLeave,
      extended,
      conversationId,
      onOpenItem,
      fileRefs,
      onOpenFileRef,
      resolveWi,
      citationWiSeq,
    ],
  );

  // Back from another screen (QA N5/F4): land on the row the user left from, at
  // the same pixel. One scroll at load was not enough — the sheet's content
  // is mounted fresh as the Modal slides in, so that first scroll ran before
  // the native content had its height (Android clamps it to 0) and long
  // markdown rows kept growing after it. So: bring the anchor row into the
  // render window, then re-apply «row top + delta» on every content-size
  // change until it settles; a drag hands control back to the user.
  const restoring = useRef(initialAnchor !== null);
  const settleTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const stopRestore = useCallback(() => {
    restoring.current = false;
    if (settleTimer.current) clearTimeout(settleTimer.current);
    settleTimer.current = null;
  }, []);
  useEffect(() => {
    if (!restoring.current) return undefined;
    const cap = setTimeout(stopRestore, RESTORE_MAX_MS);
    return () => {
      clearTimeout(cap);
      stopRestore();
    };
  }, [stopRestore]);
  const applyRestore = useCallback(() => {
    const list = listRef.current;
    if (!restoring.current || !list || !initialAnchor) return;
    const layout = list.getLayout(initialAnchor.index);
    if (!layout) return;
    list.scrollToOffset({ offset: list.getFirstItemOffset() + layout.y + initialAnchor.delta, animated: false });
    if (settleTimer.current) clearTimeout(settleTimer.current);
    settleTimer.current = setTimeout(stopRestore, RESTORE_SETTLE_MS);
  }, [listRef, initialAnchor, stopRestore]);
  const onLoad = useCallback(() => {
    const list = listRef.current;
    if (!list || !initialAnchor || !restoring.current) return;
    // Its row not there yet (المراجع still loading): content-size changes retry.
    if (initialAnchor.index >= rowCount) return;
    void list.scrollToIndex({ index: initialAnchor.index, animated: false }).then(applyRestore);
  }, [listRef, initialAnchor, rowCount, applyRestore]);

  return (
    <FlashList
      key={listKey}
      ref={listRef}
      data={rows}
      initialScrollIndex={initialAnchor && initialAnchor.index < rows.length ? initialAnchor.index : undefined}
      onLoad={onLoad}
      onContentSizeChange={applyRestore}
      onScrollBeginDrag={stopRestore}
      keyExtractor={(row) => row.key}
      getItemType={(row) => row.kind}
      renderItem={({ item: row }) => <>{renderRow(row, ctx)}</>}
      contentContainerStyle={{ paddingHorizontal: 16, paddingTop: 12, paddingBottom: 24 + ACTION_BAR_SPACE + bottomInset }}
      ListEmptyComponent={
        <AppText variant="sm" tone="muted">
          لا يوجد محتوى بعد.
        </AppText>
      }
    />
  );
}

function readAnchor(list: FlashListRef<Row> | null): ScrollAnchor | null {
  if (!list) return null;
  const index = list.getFirstVisibleIndex();
  if (index < 0) return null;
  const layout = list.getLayout(index);
  const offset = list.getAbsoluteLastScrollOffset();
  const delta = layout ? offset - (list.getFirstItemOffset() + layout.y) : 0;
  return { index, delta: Number.isFinite(delta) && delta > 0 ? delta : 0 };
}

const styles = StyleSheet.create({
  root: { flex: 1 },
  flex: { flex: 1 },
  centre: { flex: 1, alignItems: "center", justifyContent: "center", gap: 10, padding: 24 },
  banner: { paddingHorizontal: 16, paddingVertical: 8 },
  bannerRow: { flexDirection: "row", alignItems: "center", gap: 8 },
  bannerAction: { minHeight: 44, justifyContent: "center", paddingHorizontal: 4 },
  status: {
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "space-between",
    // Large font scales (QA F5): the two halves wrap instead of clipping.
    flexWrap: "wrap",
    gap: 8,
    paddingHorizontal: 16,
    paddingVertical: 6,
    borderBottomWidth: StyleSheet.hairlineWidth,
  },
  statusStart: { flexDirection: "row", alignItems: "center", gap: 6, flexShrink: 1 },
  shrink: { flexShrink: 1 },
  block: { paddingBottom: 12 },
  refsHeading: { marginTop: 12, marginBottom: 8 },
  inlineState: { flexDirection: "row", alignItems: "center", gap: 8, paddingVertical: 8, flexWrap: "wrap" },
});
