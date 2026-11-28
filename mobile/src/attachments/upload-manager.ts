import { createStore, type StoreApi } from "zustand/vanilla";

import {
  fileMatchRequestFor,
  planMatchedUpload,
  type Attachment,
  type FileMatch,
  type FileMatchDecision,
  type FileMatchRequest,
  type MatchedUploadCleanup,
  type UploadInitResponse,
  type WorkspaceItem,
} from "@contracts";

import { matchedUploadStatus } from "./file-match";
import { attachedDisplayName, libraryChipNames, MSG_ATTACH_FAILED, type LibraryFilePick } from "./library";
import { attachmentTypeFor, MSG_BAD_RESPONSE, type PickedFile, type UploadMime } from "./limits";

// F4 — composer attachments: one app-wide manager (like the chat engine), keyed
// per conversation. Port of the web's ChatInput startUploads +
// runResumableUpload (hooks/use-resumable-upload.ts):
//
//   pick → preparing (HEIC→JPEG, real type, size, PDF page estimate)
//        → init (row + upload_url) → uploading (TUS) → finalizing → completed
//   any failure → failed (Arabic text) + «إعادة المحاولة» (a fresh init)
//   remove      → abort + backend cancel (in flight / failed only — a completed
//                 chip removed before sending stays in the workspace, as web)
//
// Chips leave the composer only when the server took the send
// (`message_start`): `takeForSend().release` is the send's `onCommitted`. A
// refused send keeps them (web use-chat.ts:206-236).
//
// Phone difference: chips live per conversation for the whole app session, so
// stepping back to the list mid-upload does not lose the upload (the web
// cancels on navigation because its chip store is one global slot).
//
// «الملفات» (web parity plan 10, #11 / #12):
//   addFromLibrary → attaching → completed (the from-file call, no bytes) —
//                 origin "library"; remove only un-attaches, never deletes.
//   same file     → a picked upload in an existing conversation registers a
//                 `/files/match` question once it is prepared (the values
//                 `/init` sends); the composer takes it (`takeMatchChecks`).
//                 «استخدام الموجود» → `reuseExisting`: the chip points at the
//                 existing item (origin "existing") and the new upload is
//                 cleaned up per `planMatchedUpload` — cancelled, or deleted if
//                 it already finished (also when finalize wins the race).
//
// Pure: network, files and AppState are injected — tested in __tests__.

export type UploadStatus = "preparing" | "uploading" | "finalizing" | "attaching" | "completed" | "failed";

/** Where the chip's item comes from: a new upload, a «الملفات» pick, or an
 *  existing item the user chose in the same-file popup. */
export type AttachmentOrigin = "upload" | "library" | "existing";

export interface PendingAttachment {
  /** Local id (chip key). */
  id: string;
  conversationId: string;
  origin: AttachmentOrigin;
  /** The file's own name (carries the extension the chip shows). */
  name: string;
  /** What the chip shows instead of `name` (a library title, a matched item's
   *  title — web `displayName`); null = `name`. */
  displayName: string | null;
  /** Bytes (after conversion); null until measured (always null from «الملفات»). */
  size: number | null;
  mimeType: string | null;
  /** Local image to show as a thumbnail; null for PDFs. */
  previewUri: string | null;
  status: UploadStatus;
  /** 0..1 of the TUS bytes. */
  progress: number;
  /** `workspace_items.item_id` once `/init` (or the from-file call) answered. */
  itemId: string | null;
  error: string | null;
  /** «الملفات» file this chip holds (dedup of a second pick of the same file). */
  libraryFileId: string | null;
  /** PDF pages actually counted on the device — the OCR budget preview's
   *  input. Null = unknown, an image, or nothing to read (library / reused). */
  pageCount: number | null;
}

export interface AttachmentsState {
  byConversation: Record<string, PendingAttachment[]>;
}

export interface PreparedFile {
  uri: string;
  name: string;
  size: number;
  mimeType: UploadMime;
  /** What `/init` sends: an image 1, a PDF its counted pages — null when the
   *  count is unknown (no `page_count` then: the server counts the PDF itself,
   *  web use-resumable-upload). */
  pageCount: number | null;
  /** Pages actually counted (0 / absent = unknown) — the OCR preview only. */
  pagesFound?: number;
  previewUri: string | null;
}

/** A failure whose message is already the Arabic text for the chip. */
export class AttachmentFailure extends Error {
  constructor(message: string) {
    super(message);
    this.name = "AttachmentFailure";
  }
}

export interface UploadManagerDeps {
  /** Convert / measure / sniff / count pages; throw AttachmentFailure to refuse. */
  prepare(pick: PickedFile, signal: AbortSignal): Promise<PreparedFile>;
  initAttachment(
    conversationId: string,
    body: { filename: string; mime_type: string; size_bytes: number; page_count?: number },
  ): Promise<UploadInitResponse>;
  /** TUS the prepared bytes to `init.upload_url`. Rejects on abort. */
  upload(
    prepared: PreparedFile,
    init: UploadInitResponse,
    signal: AbortSignal,
    onProgress: (fraction: number) => void,
  ): Promise<void>;
  finalizeAttachment(itemId: string): Promise<WorkspaceItem>;
  cancelAttachment(itemId: string): Promise<unknown>;
  /** Any error → the chip's Arabic text (never raw / English / paths). */
  errorText(err: unknown): string;
  /** Resolves once the app is in the foreground (API steps never run while
   *  iOS has the app suspended). */
  whenActive(signal: AbortSignal): Promise<void>;
  /** A finished upload / library attach: refresh the conversation's workspace list. */
  onCompleted?(conversationId: string): void;
  /** «الملفات» → this conversation (`POST …/attachments/from-file`). */
  attachFromFile?(conversationId: string, fileId: string): Promise<WorkspaceItem>;
  /** A library attach failed → the chip's Arabic text (default «تعذّر إرفاق الملف»). */
  attachErrorText?(err: unknown): string;
  /** Delete the new upload's item once the existing file replaced it. */
  deleteItem?(itemId: string): Promise<unknown>;
  /** The replaced upload's leftovers were cleaned up: refresh the workspace
   *  list and «الملفات» so no orphan shows. */
  onReplaced?(conversationId: string): void;
  newId?(): string;
}

export interface AddOptions {
  /** Ask `/files/match` once the file is prepared (a pick in an EXISTING
   *  conversation — a conversation created for this pick holds no files). */
  matchExisting?: boolean;
}

/** A `/files/match` question waiting for the composer to ask it. */
export interface MatchCheck {
  /** The chip id. */
  id: string;
  request: FileMatchRequest;
}

/** The item the user chose in the same-file popup. */
export interface ExistingItem {
  itemId: string;
  title: string;
}

export interface SendAttachments {
  attachmentIds: string[];
  optimisticAttachments: Attachment[];
  /** Pass as the send's `onCommitted`: drops exactly the chips this send carried. */
  release(): void;
}

export interface UploadManager {
  store: StoreApi<AttachmentsState>;
  list(conversationId: string): PendingAttachment[];
  /** Picks must already be validated (`validatePicks`). */
  add(conversationId: string, picks: readonly PickedFile[], options?: AddOptions): void;
  /** «من الملفات» picks — already deduped and capped (`planLibraryPicks`). */
  addFromLibrary(conversationId: string, picks: readonly LibraryFilePick[]): void;
  remove(conversationId: string, id: string): void;
  retry(conversationId: string, id: string): void;
  /** `/files/match` questions registered since the last call (each once). */
  takeMatchChecks(conversationId: string): MatchCheck[];
  /** May the same-file popup still act on this chip? (a picked upload, still
   *  in the composer, not sent). */
  isOpenForMatch(conversationId: string, id: string): boolean;
  /** «استخدام الموجود»: point the chip at the existing item and clean up the
   *  new upload as `planMatchedUpload` said. */
  reuseExisting(conversationId: string, id: string, existing: ExistingItem, cleanup: MatchedUploadCleanup): void;
  /** One answer from the same-file popup, applied to one chip (web ChatInput
   *  applyMatchDecision). True when the chip now uses the existing item. */
  applyMatchDecision(conversationId: string, id: string, match: FileMatch, decision: FileMatchDecision): boolean;
  /** Any chip still preparing / uploading / finalizing. */
  hasInFlight(conversationId: string): boolean;
  /** Completed chips (the send gate counts them like typed text). */
  sendableCount(conversationId: string): number;
  /** What a send carries now. Empty lists when nothing is attached. */
  takeForSend(conversationId: string): SendAttachments;
  /** Sign-out: abort everything, cancel nothing server-side, forget all. */
  reset(): void;
}

const EMPTY: PendingAttachment[] = [];
const IN_FLIGHT: ReadonlySet<UploadStatus> = new Set<UploadStatus>(["preparing", "uploading", "finalizing", "attaching"]);

export interface AttachmentGate {
  /** Chips still preparing / uploading / finalizing / attaching — send is blocked. */
  uploading: boolean;
  /** Completed chips — they make a send possible without typed text. */
  sendable: number;
}

export function attachmentGate(chips: readonly PendingAttachment[]): AttachmentGate {
  let uploading = false;
  let sendable = 0;
  for (const c of chips) {
    if (IN_FLIGHT.has(c.status)) uploading = true;
    else if (c.status === "completed" && c.itemId) sendable++;
  }
  return { uploading, sendable };
}

interface Runtime {
  controller: AbortController;
  itemId: string | null;
  /** «استخدام الموجود» took the chip: whatever this upload still leaves
   *  behind (a row `/init` is about to open, an item finalize just made) is
   *  cleaned up when it lands. */
  replaced: boolean;
}

/** What «إعادة المحاولة» starts over from. */
type Work = { kind: "upload"; pick: PickedFile } | { kind: "library"; pick: LibraryFilePick };

function isAbort(err: unknown, signal: AbortSignal): boolean {
  return signal.aborted || (err instanceof Error && (err.name === "AbortError" || err.name === "TusAbortedError"));
}

let seq = 0;
const defaultId = () => `att-${Date.now().toString(36)}-${(seq++).toString(36)}`;

export function createUploadManager(deps: UploadManagerDeps): UploadManager {
  const store = createStore<AttachmentsState>()(() => ({ byConversation: {} }));
  /** In-flight work per chip id. */
  const runtimes = new Map<string, Runtime>();
  /** The original pick per chip id — «إعادة المحاولة» starts over from it. */
  const work = new Map<string, Work>();
  /** Chips to ask `/files/match` about once prepared (asked once per chip). */
  const matchWanted = new Set<string>();
  /** Questions registered, not yet taken by the composer. */
  const matchChecks = new Map<string, { conversationId: string; request: FileMatchRequest }>();
  /** Chips a send already carried: the same-file popup never acts on them. */
  const closed = new Set<string>();
  const newId = deps.newId ?? defaultId;

  const list = (conversationId: string) => store.getState().byConversation[conversationId] ?? EMPTY;
  const find = (conversationId: string, id: string) => list(conversationId).find((a) => a.id === id);

  const patch = (conversationId: string, id: string, partial: Partial<PendingAttachment>) => {
    store.setState((s) => {
      const current = s.byConversation[conversationId];
      if (!current?.some((a) => a.id === id)) return s;
      return {
        byConversation: {
          ...s.byConversation,
          [conversationId]: current.map((a) => (a.id === id ? { ...a, ...partial } : a)),
        },
      };
    });
  };

  const append = (conversationId: string, added: PendingAttachment[]) => {
    store.setState((s) => ({
      byConversation: { ...s.byConversation, [conversationId]: [...(s.byConversation[conversationId] ?? []), ...added] },
    }));
  };

  const drop = (conversationId: string, ids: ReadonlySet<string>) => {
    store.setState((s) => {
      const current = s.byConversation[conversationId];
      if (!current) return s;
      const next = current.filter((a) => !ids.has(a.id));
      const byConversation = { ...s.byConversation };
      if (next.length) byConversation[conversationId] = next;
      else delete byConversation[conversationId];
      return { byConversation };
    });
  };

  const cancelOnServer = (itemId: string | null) => {
    if (itemId) deps.cancelAttachment(itemId).catch(() => undefined);
  };

  /** The replaced upload's leftover goes, then the lists refresh (web
   *  ChatInput cleanUpReplacedUpload). Best-effort. */
  const cleanUpReplaced = (conversationId: string, action: "cancel" | "delete", itemId: string | null) => {
    if (!itemId) return;
    void Promise.resolve()
      .then(() => (action === "cancel" ? deps.cancelAttachment(itemId) : deps.deleteItem?.(itemId)))
      .catch(() => undefined)
      .then(() => deps.onReplaced?.(conversationId));
  };

  const chip = (
    conversationId: string,
    fields: Pick<PendingAttachment, "origin" | "name" | "size" | "mimeType" | "status"> &
      Partial<Pick<PendingAttachment, "displayName" | "libraryFileId">>,
  ): PendingAttachment => ({
    id: newId(),
    conversationId,
    displayName: null,
    previewUri: null,
    progress: 0,
    itemId: null,
    error: null,
    libraryFileId: null,
    pageCount: null,
    ...fields,
  });

  const runUpload = async (conversationId: string, id: string, pick: PickedFile, rt: Runtime) => {
    const { signal } = rt.controller;
    const alive = () => !signal.aborted && runtimes.get(id) === rt;
    try {
      const prepared = await deps.prepare(pick, signal);
      if (!alive()) return;
      // The match question uses exactly what `/init` is about to send.
      if (matchWanted.delete(id)) {
        const request = fileMatchRequestFor(
          { name: prepared.name, size: prepared.size, type: prepared.mimeType },
          conversationId,
        );
        if (request) matchChecks.set(id, { conversationId, request });
      }
      const counted = prepared.mimeType === "application/pdf" && (prepared.pagesFound ?? 0) > 0;
      patch(conversationId, id, {
        name: prepared.name,
        size: prepared.size,
        mimeType: prepared.mimeType,
        previewUri: prepared.previewUri,
        pageCount: counted ? (prepared.pagesFound as number) : null,
      });

      await deps.whenActive(signal);
      const init = await deps.initAttachment(conversationId, {
        filename: prepared.name,
        mime_type: prepared.mimeType,
        size_bytes: prepared.size,
        page_count: prepared.pageCount ?? undefined,
      });
      if (!init.item_id) throw new AttachmentFailure(MSG_BAD_RESPONSE);
      rt.itemId = init.item_id;
      // Removed (or replaced by the existing file) while /init was in
      // flight: the row exists now — cancel it.
      if (!alive()) {
        if (rt.replaced) cleanUpReplaced(conversationId, "cancel", init.item_id);
        else cancelOnServer(init.item_id);
        return;
      }
      patch(conversationId, id, { itemId: init.item_id, status: "uploading", progress: 0 });

      await deps.upload(prepared, init, signal, (fraction) => {
        if (alive()) patch(conversationId, id, { progress: Math.max(0, Math.min(1, fraction)) });
      });
      if (!alive()) return;
      patch(conversationId, id, { status: "finalizing", progress: 1 });

      await deps.whenActive(signal);
      const row = await deps.finalizeAttachment(init.item_id);
      if (!alive()) {
        // Finalize won the race against the replacement's cancel: delete the copy.
        if (rt.replaced) cleanUpReplaced(conversationId, "delete", row.item_id || init.item_id);
        return;
      }
      runtimes.delete(id);
      patch(conversationId, id, { status: "completed", progress: 1, itemId: row.item_id || init.item_id, error: null });
      deps.onCompleted?.(conversationId);
    } catch (err) {
      if (isAbort(err, signal) || runtimes.get(id) !== rt) return;
      runtimes.delete(id);
      patch(conversationId, id, { status: "failed", error: deps.errorText(err) });
    }
  };

  const runLibrary = async (conversationId: string, id: string, pick: LibraryFilePick, rt: Runtime) => {
    const { signal } = rt.controller;
    const alive = () => !signal.aborted && runtimes.get(id) === rt;
    try {
      if (!deps.attachFromFile) throw new AttachmentFailure(MSG_ATTACH_FAILED);
      await deps.whenActive(signal);
      const row = await deps.attachFromFile(conversationId, pick.fileId);
      // The item is in the conversation now, chip or not (web refreshes either way).
      deps.onCompleted?.(conversationId);
      if (!alive()) return;
      runtimes.delete(id);
      patch(conversationId, id, {
        status: "completed",
        progress: 1,
        itemId: row.item_id,
        displayName: attachedDisplayName(row.title, pick),
        error: null,
      });
    } catch (err) {
      if (isAbort(err, signal) || runtimes.get(id) !== rt) return;
      runtimes.delete(id);
      const text = err instanceof AttachmentFailure ? err.message : (deps.attachErrorText?.(err) ?? MSG_ATTACH_FAILED);
      patch(conversationId, id, { status: "failed", error: text });
    }
  };

  const start = (conversationId: string, id: string, job: Work) => {
    const rt: Runtime = { controller: new AbortController(), itemId: null, replaced: false };
    runtimes.set(id, rt);
    if (job.kind === "upload") void runUpload(conversationId, id, job.pick, rt);
    else void runLibrary(conversationId, id, job.pick, rt);
  };

  const forget = (id: string) => {
    runtimes.get(id)?.controller.abort();
    runtimes.delete(id);
    work.delete(id);
    matchWanted.delete(id);
    matchChecks.delete(id);
    closed.delete(id);
  };

  const manager: UploadManager = {
    store,
    list,
    add(conversationId, files, options = {}) {
      if (!files.length) return;
      const added = files.map((pick) =>
        chip(conversationId, { origin: "upload", name: pick.name, size: pick.size, mimeType: pick.mimeType, status: "preparing" }),
      );
      append(conversationId, added);
      added.forEach((a, i) => {
        const job: Work = { kind: "upload", pick: files[i] };
        work.set(a.id, job);
        if (options.matchExisting) matchWanted.add(a.id);
        start(conversationId, a.id, job);
      });
    },
    addFromLibrary(conversationId, libraryPicks) {
      if (!libraryPicks.length) return;
      const added = libraryPicks.map((pick) => {
        const { name, displayName } = libraryChipNames(pick);
        return chip(conversationId, {
          origin: "library",
          name,
          displayName,
          size: null,
          mimeType: pick.mimeType,
          status: "attaching",
          libraryFileId: pick.fileId,
        });
      });
      append(conversationId, added);
      added.forEach((a, i) => {
        const job: Work = { kind: "library", pick: libraryPicks[i] };
        work.set(a.id, job);
        start(conversationId, a.id, job);
      });
    },
    remove(conversationId, id) {
      const current = find(conversationId, id);
      const rt = runtimes.get(id);
      forget(id);
      drop(conversationId, new Set([id]));
      // A completed upload stays in the workspace (web); a «الملفات» or
      // reused chip only un-attaches — its item is never touched.
      if (!current || current.status === "completed" || current.origin !== "upload") return;
      // In flight or failed: the half-made row goes (a pending /init cancels
      // itself when it lands — see runUpload()).
      cancelOnServer(current.itemId ?? rt?.itemId ?? null);
    },
    retry(conversationId, id) {
      const current = find(conversationId, id);
      const job = work.get(id);
      if (!current || current.status !== "failed" || !job) return;
      if (job.kind === "library") {
        patch(conversationId, id, { status: "attaching", error: null });
        start(conversationId, id, job);
        return;
      }
      // The failed attempt's row is abandoned (soft-deleted) — retry opens a new one.
      cancelOnServer(current.itemId);
      patch(conversationId, id, { status: "preparing", progress: 0, itemId: null, error: null, pageCount: null });
      start(conversationId, id, job);
    },
    takeMatchChecks(conversationId) {
      const out: MatchCheck[] = [];
      for (const [id, check] of matchChecks) {
        if (check.conversationId !== conversationId) continue;
        matchChecks.delete(id);
        if (find(conversationId, id)) out.push({ id, request: check.request });
      }
      return out;
    },
    isOpenForMatch(conversationId, id) {
      const current = find(conversationId, id);
      return !!current && current.origin === "upload" && !closed.has(id);
    },
    reuseExisting(conversationId, id, existing, cleanup) {
      const current = find(conversationId, id);
      if (!current || current.origin !== "upload" || closed.has(id)) return;
      const rt = runtimes.get(id);
      if (rt) {
        rt.replaced = true;
        runtimes.delete(id);
        rt.controller.abort();
      }
      work.delete(id);
      matchWanted.delete(id);
      matchChecks.delete(id);
      // Web: the chip re-points through the same field every ready upload
      // uses; a reused file is not read again — no pages for the OCR preview.
      patch(conversationId, id, {
        origin: "existing",
        status: "completed",
        progress: 1,
        itemId: existing.itemId,
        displayName: existing.title.trim() || null,
        error: null,
        pageCount: null,
      });
      const newItemId = current.itemId ?? rt?.itemId ?? null;
      if (cleanup === "cancel_upload") cleanUpReplaced(conversationId, "cancel", newItemId);
      else if (cleanup === "delete_new_item") cleanUpReplaced(conversationId, "delete", newItemId);
      // A failed attempt's row goes, as on remove / retry.
      else if (current.status === "failed") cancelOnServer(newItemId);
      // `cancel_upload_once_started`: runUpload() cancels the row the moment /init lands.
    },
    applyMatchDecision(conversationId, id, match, decision) {
      const current = find(conversationId, id);
      if (!current || !manager.isOpenForMatch(conversationId, id)) return false;
      const plan = planMatchedUpload({
        match,
        answer: decision,
        upload: { status: matchedUploadStatus(current.status), itemId: current.itemId },
      });
      if (!plan.useExisting) return false;
      manager.reuseExisting(conversationId, id, { itemId: match.item_id, title: match.title }, plan.cleanup);
      return true;
    },
    hasInFlight(conversationId) {
      return list(conversationId).some((a) => IN_FLIGHT.has(a.status));
    },
    sendableCount(conversationId) {
      return list(conversationId).filter((a) => a.status === "completed" && a.itemId).length;
    },
    takeForSend(conversationId) {
      const chips = list(conversationId);
      const ready = chips.filter((a) => a.status === "completed" && a.itemId);
      // Sending never waits on the same-file popup: an answer landing after
      // this is ignored for every chip here (web closedKeysRef), sent or not.
      for (const a of chips) closed.add(a.id);
      // Released on commit: what the user saw at send time (completed + failed —
      // the web drops failed chips with the send too). In-flight ones stay.
      const sent = new Set(chips.filter((a) => !IN_FLIGHT.has(a.status)).map((a) => a.id));
      return {
        attachmentIds: ready.map((a) => a.itemId as string),
        optimisticAttachments: ready.map((a) => ({
          id: a.id,
          document_id: a.itemId as string,
          attachment_type: attachmentTypeFor(a.mimeType ?? ""),
          filename: a.displayName ?? a.name,
          file_size: a.size ?? 0,
          kind: "attachment" as const,
        })),
        release: () => {
          for (const chipId of sent) forget(chipId);
          drop(conversationId, sent);
        },
      };
    },
    reset() {
      for (const rt of runtimes.values()) rt.controller.abort();
      runtimes.clear();
      work.clear();
      matchWanted.clear();
      matchChecks.clear();
      closed.clear();
      store.setState({ byConversation: {} });
    },
  };

  return manager;
}
