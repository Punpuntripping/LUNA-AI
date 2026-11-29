/// <reference types="node" />
import assert from "node:assert/strict";
import { describe, test } from "node:test";

import type { FileMatch, LibraryFile, UploadInitResponse, WorkspaceItem } from "@contracts";

import type { UsageReport } from "@/api/usage";

import { chipExtension, chipRemoveLabel, chipStatusText, isChipInFlight } from "../chip-model";
import {
  clampMatchStep,
  decisionsFor,
  dropMatch,
  enqueueMatch,
  fileMatchTitle,
  matchedUploadStatus,
  shouldProposeMatch,
} from "../file-match";
import {
  attachedDisplayName,
  filterLibraryFiles,
  LIBRARY_SEARCH_FROM,
  libraryChipNames,
  libraryFileLabel,
  libraryFilePick,
  libraryFileTypeLabel,
  MSG_ATTACH_FAILED,
  planLibraryPicks,
  type LibraryFilePick,
} from "../library";
import { MAX_ATTACHMENTS, MSG_TOO_MANY, type PickedFile } from "../limits";
import { budgetFromUsage, formatRanges, ocrBudgetLine, pickPages, planFiles } from "../ocr-budget";
import { countPdfPages, createPdfPageCounter } from "../pdf-pages";
import { TusAbortedError } from "../tus";
import { createUploadManager, type PendingAttachment, type PreparedFile, type UploadManagerDeps } from "../upload-manager";

const tick = () => new Promise((r) => setTimeout(r, 0));
const enc = new TextEncoder();

// ---------------------------------------------------------------- OCR budget

const DAY = 24 * 60 * 60 * 1000;
const NOW = Date.parse("2026-11-28T10:00:00Z");

function usage(limit: number | null, used: number, plan: Partial<NonNullable<UsageReport["plan"]>> = {}): UsageReport {
  return {
    plan: { plan_id: "pro", name_ar: "احترافي", expires_at: null, expired: false, ...plan },
    ocr: { monthly: { used, limit, pct: 0, resets_at: null } },
  };
}

describe("ocr budget (port of frontend/lib/ocr-budget.ts)", () => {
  test("budgetFromUsage: none when locked / no bar; unlimited; per-file cap ⅔; lifted when the plan ends within 7 days", () => {
    assert.equal(budgetFromUsage(undefined, NOW), null);
    assert.equal(budgetFromUsage({ locked: true, ocr: { monthly: { used: 0, limit: 100, pct: 0, resets_at: null } } }, NOW), null);
    assert.equal(budgetFromUsage({ ocr: { monthly: null } }, NOW), null);
    assert.deepEqual(budgetFromUsage(usage(null, 12.7), NOW), { total: null, used: 12, perFileCap: null });
    assert.deepEqual(budgetFromUsage(usage(300, 50), NOW), { total: 300, used: 50, perFileCap: 200 });
    const soon = new Date(NOW + 3 * DAY).toISOString();
    assert.deepEqual(budgetFromUsage(usage(300, 50, { expires_at: soon }), NOW), { total: 300, used: 50, perFileCap: null });
    const later = new Date(NOW + 30 * DAY).toISOString();
    assert.equal(budgetFromUsage(usage(300, 50, { expires_at: later }), NOW)?.perFileCap, 200);
    assert.equal(budgetFromUsage(usage(300, 50, { expires_at: soon, expired: true }), NOW)?.perFileCap, 200);
    assert.equal(budgetFromUsage(usage(1, 0), NOW)?.perFileCap, 1);
  });

  test("pickPages: all when n ≥ total; else first block + middle + last ⌊n/5⌋", () => {
    assert.deepEqual(pickPages(5, 0), []);
    assert.deepEqual(pickPages(3, 10), [1, 2, 3]);
    const picked = pickPages(100, 10);
    assert.equal(picked.length, 10);
    assert.deepEqual(picked.slice(0, 6), [1, 2, 3, 4, 5, 6]);
    assert.deepEqual(picked.slice(-2), [99, 100]);
    assert.ok(picked[6] > 6 && picked[7] === picked[6] + 1 && picked[7] < 99);
  });

  test("planFiles: smallest first, unknown lengths left out, the remaining pages shared", () => {
    const budget = { total: 100, used: 40, perFileCap: 50 };
    const plan = planFiles(
      [
        { id: "big", pageCount: 80 },
        { id: "unknown", pageCount: null },
        { id: "small", pageCount: 20 },
      ],
      budget,
    );
    assert.equal(plan.has("unknown"), false);
    assert.equal(plan.get("small")?.pages.length, 20);
    // 60 left − 20 → 40, under the 50 cap.
    assert.equal(plan.get("big")?.pages.length, 40);
    assert.equal(plan.get("big")?.totalPages, 80);
  });

  test("formatRanges: Latin digits, en dash, Arabic comma", () => {
    assert.equal(formatRanges([1, 2, 3, 7, 9, 10]), "1–3، 7، 9–10");
    assert.equal(formatRanges([]), "");
  });

  test("ocrBudgetLine: the web card's two lines; nothing when covered or failed", () => {
    assert.equal(ocrBudgetLine(null, false), null);
    assert.equal(ocrBudgetLine({ pages: [1, 2], totalPages: 2 }, false), null);
    assert.equal(ocrBudgetLine({ pages: [1], totalPages: 2 }, true), null);
    const partial = ocrBudgetLine({ pages: [1, 2, 3, 9, 10], totalPages: 10 }, false);
    assert.equal(partial?.text, "5 من 10 صفحة بـOCR، والبقية من نص الملف");
    assert.ok(partial?.hint.startsWith("الصفحات التي سنستخرجها بـOCR حسب رصيدك: 1–3، 9–10."));
    const none = ocrBudgetLine({ pages: [], totalPages: 10 }, false);
    assert.equal(none?.text, "نفد رصيد OCR: سنستخرج نص الملف");
    assert.ok(none?.hint.startsWith("نفد رصيد استخراج الملفات (OCR)"));
    assert.ok(!/[٠-٩]/.test(`${partial?.text}${partial?.hint}${none?.text}`));
  });

  test("pdf counter: `found()` is the raw count (0 = unknown) while `end()` keeps the 1-page floor", () => {
    const empty = createPdfPageCounter();
    empty.feed(enc.encode("%PDF-1.7 /ObjStm only"));
    assert.equal(empty.end(), 1);
    assert.equal(empty.found(), 0);
    const two = createPdfPageCounter();
    two.feed(enc.encode("<< /Type /Pages /Kids [] >> << /Type /Page >> << /Type/Page >>"));
    assert.equal(two.end(), 2);
    assert.equal(two.found(), 2);
    assert.equal(countPdfPages(enc.encode("nothing")), 1);
  });
});

// ---------------------------------------------------------------- «من الملفات»

function libFile(partial: Partial<LibraryFile> = {}): LibraryFile {
  return {
    item_id: "item-1",
    title: "عقد إيجار",
    filename: "lease.pdf",
    mime_type: "application/pdf",
    doc_type: "contract",
    summary_preview: "",
    page_count: 3,
    chars: 100,
    has_sections: false,
    original_available: true,
    conversation_id: null,
    wi_seq: null,
    copies: 1,
    created_at: "2026-11-20T10:00:00Z",
    ...partial,
  };
}

const libPick = (fileId: string, partial: Partial<LibraryFilePick> = {}): LibraryFilePick => ({
  fileId,
  title: "عقد إيجار",
  filename: "lease.pdf",
  mimeType: "application/pdf",
  ...partial,
});

describe("library picks", () => {
  test("the pick uses file_id when the row has one, else item_id (web)", () => {
    assert.equal(libraryFilePick(libFile()).fileId, "item-1");
    assert.equal(libraryFilePick(libFile({ file_id: "file-9" })).fileId, "file-9");
    assert.deepEqual(libraryFilePick(libFile({ file_id: "f" })), {
      fileId: "f",
      title: "عقد إيجار",
      filename: "lease.pdf",
      mimeType: "application/pdf",
    });
  });

  test("row label: title, else file name, else «ملف»; type word unless «أخرى» / untyped", () => {
    assert.equal(libraryFileLabel({ title: " عقد ", filename: "a.pdf" }), "عقد");
    assert.equal(libraryFileLabel({ title: "  ", filename: "a.pdf" }), "a.pdf");
    assert.equal(libraryFileLabel({ title: "", filename: null }), "ملف");
    assert.equal(libraryFileTypeLabel({ doc_type: "other" }), null);
    assert.equal(libraryFileTypeLabel({ doc_type: null }), null);
    assert.equal(typeof libraryFileTypeLabel({ doc_type: "judgment" }), "string");
  });

  test("search shows from 7 files; an empty query keeps the list", () => {
    assert.equal(LIBRARY_SEARCH_FROM, 7);
    const files = [libFile({ item_id: "a", title: "حكم تجاري" }), libFile({ item_id: "b", title: "عقد عمل" })];
    assert.deepEqual(filterLibraryFiles(files, " ").map((f) => f.item_id), ["a", "b"]);
    assert.deepEqual(filterLibraryFiles(files, "تجاري").map((f) => f.item_id), ["a"]);
  });

  test("chip names: name keeps the extension, display = title (web attachLibraryFiles)", () => {
    assert.deepEqual(libraryChipNames(libPick("f")), { name: "lease.pdf", displayName: "عقد إيجار" });
    assert.deepEqual(libraryChipNames(libPick("f", { filename: null, title: " " })), { name: "ملف", displayName: "ملف" });
    assert.equal(attachedDisplayName("  عنوان الخادم ", libPick("f")), "عنوان الخادم");
    assert.equal(attachedDisplayName(null, libPick("f")), "عقد إيجار");
  });

  test("planLibraryPicks: a file already held is skipped; the file cap is shared with uploads", () => {
    const held = [{ libraryFileId: "f1" }, { libraryFileId: null }];
    assert.deepEqual(planLibraryPicks(held, [libPick("f1")]), { kind: "nothing" });
    assert.deepEqual(planLibraryPicks(held, [libPick("f2")]), { kind: "attach", picks: [libPick("f2")] });
    const full = Array.from({ length: MAX_ATTACHMENTS }, () => ({ libraryFileId: null }));
    assert.deepEqual(planLibraryPicks(full, [libPick("f2")]), { kind: "error", error: MSG_TOO_MANY });
    assert.deepEqual(planLibraryPicks([], [libPick("f2"), libPick("f2")]), { kind: "attach", picks: [libPick("f2")] });
  });
});

// ---------------------------------------------------------------- same-file popup

const match = (partial: Partial<FileMatch> = {}): FileMatch => ({
  item_id: "old-item",
  title: "عقد إيجار",
  created_at: "2026-11-20T10:00:00Z",
  same_conversation: true,
  wi_seq: 3,
  ...partial,
});

describe("file match (pure)", () => {
  test("chip states map onto the contract's upload states", () => {
    assert.equal(matchedUploadStatus("preparing"), "queued");
    assert.equal(matchedUploadStatus("uploading"), "uploading");
    assert.equal(matchedUploadStatus("finalizing"), "uploading");
    assert.equal(matchedUploadStatus("completed"), "completed");
    assert.equal(matchedUploadStatus("failed"), "failed");
  });

  test("proposed only: same conversation, still pending, never «ننصح بإعادة إرفاق»", () => {
    const ok = { stillPending: true, reattachAdvised: false };
    assert.equal(shouldProposeMatch(match(), ok), true);
    assert.equal(shouldProposeMatch(null, ok), false);
    assert.equal(shouldProposeMatch(match({ same_conversation: false }), ok), false);
    assert.equal(shouldProposeMatch(match({ item_id: "" }), ok), false);
    assert.equal(shouldProposeMatch(match(), { stillPending: false, reattachAdvised: false }), false);
    assert.equal(shouldProposeMatch(match(), { stillPending: true, reattachAdvised: true }), false);
  });

  test("queue: a key joins once, leaves on drop; unanswered = «رفع نسخة جديدة»", () => {
    let q = enqueueMatch([], { key: "a", match: match() });
    q = enqueueMatch(q, { key: "a", match: match() });
    q = enqueueMatch(q, { key: "b", match: match({ item_id: "x" }) });
    assert.deepEqual(q.map((i) => i.key), ["a", "b"]);
    assert.deepEqual(dropMatch(q, "a").map((i) => i.key), ["b"]);
    assert.deepEqual(
      decisionsFor(q, { b: "use_existing" }).map((d) => [d.key, d.decision]),
      [
        ["a", "upload_new"],
        ["b", "use_existing"],
      ],
    );
  });

  test("step stays inside the list; titles", () => {
    assert.equal(clampMatchStep(3, 2), 1);
    assert.equal(clampMatchStep(-1, 2), 0);
    assert.equal(clampMatchStep(2, 0), 0);
    assert.equal(fileMatchTitle(1), "ملف موجود ضمن ملفاتك");
    assert.equal(fileMatchTitle(2), "ملفات موجودة ضمن ملفاتك");
  });
});

// ---------------------------------------------------------------- chip text

const chipFields = (partial: Partial<PendingAttachment>): PendingAttachment => ({
  id: "c",
  conversationId: "c1",
  origin: "upload",
  name: "عقد.pdf",
  displayName: null,
  size: 2 * 1024 * 1024,
  mimeType: "application/pdf",
  previewUri: null,
  status: "completed",
  progress: 1,
  itemId: "wi1",
  error: null,
  libraryFileId: null,
  pageCount: null,
  ...partial,
});

describe("chip model", () => {
  test("status lines (web AttachmentUploadCard), LTR runs isolated", () => {
    assert.equal(chipStatusText(chipFields({})), "⁦PDF · 2.0 MB⁩");
    assert.equal(chipStatusText(chipFields({ origin: "library", size: null })), "⁦PDF⁩ · من الملفات");
    assert.equal(chipStatusText(chipFields({ status: "attaching", origin: "library" })), "جارٍ الإرفاق…");
    assert.equal(chipStatusText(chipFields({ status: "preparing" })), "جارٍ التجهيز…");
    assert.equal(chipStatusText(chipFields({ status: "uploading", progress: 0.42 })), "⁦42% · 2.0 MB⁩");
    assert.equal(chipStatusText(chipFields({ status: "failed" })), "فشل الرفع");
    assert.equal(chipStatusText(chipFields({ status: "failed", origin: "library" })), MSG_ATTACH_FAILED);
    assert.equal(chipStatusText(chipFields({ status: "failed", error: "خطأ" })), "خطأ");
    assert.equal(chipExtension("بدون امتداد"), "FILE");
  });

  test("✕ labels: a «الملفات» chip only leaves the message", () => {
    assert.equal(chipRemoveLabel({ origin: "library", status: "attaching" }), "إزالة من الرسالة");
    assert.equal(chipRemoveLabel({ origin: "upload", status: "uploading" }), "إلغاء الرفع");
    assert.equal(chipRemoveLabel({ origin: "existing", status: "completed" }), "حذف الملف");
    assert.equal(isChipInFlight({ status: "attaching" }), true);
  });
});

// ---------------------------------------------------------------- manager

interface Deferred<T> {
  promise: Promise<T>;
  resolve: (v: T) => void;
  reject: (e: unknown) => void;
}
function deferred<T>(): Deferred<T> {
  let resolve!: (v: T) => void;
  let reject!: (e: unknown) => void;
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

const pick = (name: string, size = 2000): PickedFile => ({ uri: `file:///${name}`, name, size, mimeType: "application/pdf" });

function harness() {
  const log: string[] = [];
  const uploads: Deferred<void>[] = [];
  const attaches: Deferred<WorkspaceItem>[] = [];
  let item = 0;
  let id = 0;
  let initHold: Deferred<void> | null = null;
  let finalizeHold: Deferred<void> | null = null;
  const deps: UploadManagerDeps = {
    async prepare(p): Promise<PreparedFile> {
      // The bytes decide the name / size `/init` sends (a HEIC becomes .jpg).
      return { uri: p.uri, name: `prepared-${p.name}`, size: 4321, mimeType: "application/pdf", pageCount: 7, pagesFound: 7, previewUri: null };
    },
    async initAttachment(conversationId, body) {
      if (initHold) await initHold.promise;
      item++;
      log.push(`init:${conversationId}:${body.filename}`);
      return { item_id: `new${item}`, storage_path: "p", bucket: "b", upload_url: "u", expires_at: "" } as UploadInitResponse;
    },
    upload(_p, init, signal) {
      const d = deferred<void>();
      uploads.push(d);
      signal.addEventListener("abort", () => d.reject(new TusAbortedError()));
      log.push(`upload:${init.item_id}`);
      return d.promise;
    },
    async finalizeAttachment(itemId) {
      if (finalizeHold) await finalizeHold.promise;
      log.push(`finalize:${itemId}`);
      return { item_id: itemId } as WorkspaceItem;
    },
    async cancelAttachment(itemId) {
      log.push(`cancel:${itemId}`);
      return { success: true };
    },
    errorText: () => "فشل رفع الملف. يرجى المحاولة مرة أخرى.",
    whenActive: async () => undefined,
    onCompleted: (c) => log.push(`completed:${c}`),
    attachFromFile(conversationId, fileId) {
      const d = deferred<WorkspaceItem>();
      attaches.push(d);
      log.push(`attach:${conversationId}:${fileId}`);
      return d.promise;
    },
    attachErrorText: () => "الملف غير موجود",
    async deleteItem(itemId) {
      log.push(`delete:${itemId}`);
      return { success: true };
    },
    onReplaced: (c) => log.push(`replaced:${c}`),
    newId: () => `chip${++id}`,
  };
  return {
    manager: createUploadManager(deps),
    log,
    uploads,
    attaches,
    holdInit: () => (initHold = deferred<void>()),
    holdFinalize: () => (finalizeHold = deferred<void>()),
  };
}

async function settle(n = 4) {
  for (let i = 0; i < n; i++) await tick();
}

describe("upload manager — «من الملفات»", () => {
  test("attaching → completed with the server's item and title; blocks send meanwhile; refreshes the workspace", async () => {
    const { manager, log, attaches } = harness();
    manager.addFromLibrary("c1", [libPick("f1")]);
    const [chip] = manager.list("c1");
    assert.equal(chip.status, "attaching");
    assert.equal(chip.origin, "library");
    assert.equal(chip.displayName, "عقد إيجار");
    assert.equal(chip.libraryFileId, "f1");
    assert.equal(manager.hasInFlight("c1"), true);
    await tick();
    attaches[0].resolve({ item_id: "lib-item", title: "عقد الإيجار 2026" } as WorkspaceItem);
    await settle();
    const done = manager.list("c1")[0];
    assert.equal(done.status, "completed");
    assert.equal(done.itemId, "lib-item");
    assert.equal(done.displayName, "عقد الإيجار 2026");
    assert.equal(done.pageCount, null, "a library file is not read again — no OCR preview");
    assert.deepEqual(log, ["attach:c1:f1", "completed:c1"]);
    const send = manager.takeForSend("c1");
    assert.deepEqual(send.attachmentIds, ["lib-item"]);
    assert.equal(send.optimisticAttachments[0].filename, "عقد الإيجار 2026");
  });

  test("a failed attach shows the Arabic text; «إعادة المحاولة» calls it again; removing never cancels or deletes", async () => {
    const { manager, log, attaches } = harness();
    manager.addFromLibrary("c1", [libPick("f1")]);
    await tick();
    attaches[0].reject(new Error("404"));
    await settle();
    assert.equal(manager.list("c1")[0].status, "failed");
    assert.equal(manager.list("c1")[0].error, "الملف غير موجود");
    manager.retry("c1", "chip1");
    assert.equal(manager.list("c1")[0].status, "attaching");
    await tick();
    assert.equal(attaches.length, 2);
    manager.remove("c1", "chip1");
    attaches[1].resolve({ item_id: "lib-item", title: "x" } as WorkspaceItem);
    await settle();
    assert.equal(manager.list("c1").length, 0);
    assert.ok(!log.some((l) => l.startsWith("cancel") || l.startsWith("delete")));
    assert.ok(log.includes("completed:c1"), "the item landed anyway — the workspace list is refreshed");
  });
});

describe("upload manager — same-file match", () => {
  test("a pick in an existing conversation registers ONE question with what /init sends", async () => {
    const { manager } = harness();
    manager.add("c1", [pick("a.pdf")], { matchExisting: true });
    manager.add("c1", [pick("b.pdf")]);
    assert.deepEqual(manager.takeMatchChecks("c1"), [], "nothing before the file is prepared");
    await tick();
    assert.deepEqual(manager.takeMatchChecks("c1"), [
      {
        id: "chip1",
        request: { filename: "prepared-a.pdf", size_bytes: 4321, mime_type: "application/pdf", conversation_id: "c1" },
      },
    ]);
    assert.deepEqual(manager.takeMatchChecks("c1"), [], "taken once");
    assert.deepEqual(manager.takeMatchChecks("c2"), []);
    assert.equal(manager.list("c1")[0].pageCount, 7, "counted PDF pages feed the OCR preview");
  });

  test("«استخدام الموجود» mid-upload: chip → existing item, the new upload is cancelled, lists refreshed", async () => {
    const { manager, log, uploads } = harness();
    manager.add("c1", [pick("a.pdf")], { matchExisting: true });
    await tick();
    assert.equal(manager.list("c1")[0].status, "uploading");
    assert.equal(manager.applyMatchDecision("c1", "chip1", match(), "use_existing"), true);
    const [chip] = manager.list("c1");
    assert.equal(chip.origin, "existing");
    assert.equal(chip.status, "completed");
    assert.equal(chip.itemId, "old-item");
    assert.equal(chip.displayName, "عقد إيجار");
    assert.equal(chip.pageCount, null);
    await settle();
    assert.ok(log.includes("cancel:new1"));
    assert.ok(log.includes("replaced:c1"));
    assert.ok(!log.includes("finalize:new1"));
    assert.equal(uploads.length, 1);
    assert.deepEqual(manager.takeForSend("c1").attachmentIds, ["old-item"]);
    // Removing it now only un-attaches the existing file.
    manager.remove("c1", "chip1");
    await settle();
    assert.equal(log.filter((l) => l.startsWith("cancel")).length, 1);
  });

  test("«رفع نسخة جديدة» changes nothing", async () => {
    const { manager, log } = harness();
    manager.add("c1", [pick("a.pdf")], { matchExisting: true });
    await tick();
    assert.equal(manager.applyMatchDecision("c1", "chip1", match(), "upload_new"), false);
    assert.equal(manager.list("c1")[0].origin, "upload");
    assert.equal(manager.list("c1")[0].itemId, "new1");
    assert.ok(!log.some((l) => l.startsWith("cancel")));
  });

  test("answered after the upload finished: the new item is deleted", async () => {
    const { manager, log, uploads } = harness();
    manager.add("c1", [pick("a.pdf")], { matchExisting: true });
    await tick();
    uploads[0].resolve();
    await settle();
    assert.equal(manager.list("c1")[0].status, "completed");
    manager.applyMatchDecision("c1", "chip1", match(), "use_existing");
    await settle();
    assert.ok(log.includes("delete:new1"));
    assert.ok(log.includes("replaced:c1"));
    assert.equal(manager.list("c1")[0].itemId, "old-item");
  });

  test("answered before /init landed: the row is cancelled the moment it opens", async () => {
    const { manager, log, holdInit } = harness();
    const hold = holdInit();
    manager.add("c1", [pick("a.pdf")], { matchExisting: true });
    await tick(); // prepared; /init in flight
    manager.applyMatchDecision("c1", "chip1", match(), "use_existing");
    assert.equal(manager.list("c1")[0].itemId, "old-item");
    hold.resolve();
    await settle();
    assert.ok(log.includes("cancel:new1"));
    assert.ok(log.includes("replaced:c1"));
    assert.ok(!log.some((l) => l.startsWith("upload")));
  });

  test("finalize wins the race against the cancel: the copy it made is deleted", async () => {
    const { manager, log, uploads, holdFinalize } = harness();
    const hold = holdFinalize();
    manager.add("c1", [pick("a.pdf")], { matchExisting: true });
    await tick();
    uploads[0].resolve();
    await settle();
    assert.equal(manager.list("c1")[0].status, "finalizing");
    manager.applyMatchDecision("c1", "chip1", match(), "use_existing");
    hold.resolve();
    await settle();
    assert.ok(log.includes("cancel:new1"));
    assert.ok(log.includes("delete:new1"));
    assert.equal(manager.list("c1")[0].itemId, "old-item");
    assert.equal(manager.list("c1")[0].status, "completed");
  });

  test("never acts after a send took the chip, on a match that IS the new upload, or on a library chip", async () => {
    const { manager, uploads } = harness();
    manager.add("c1", [pick("a.pdf")], { matchExisting: true });
    await tick();
    uploads[0].resolve();
    await settle();
    assert.equal(manager.applyMatchDecision("c1", "chip1", match({ item_id: "new1" }), "use_existing"), false);
    manager.takeForSend("c1"); // refused send: the chip stays, but is closed to the popup
    assert.equal(manager.isOpenForMatch("c1", "chip1"), false);
    assert.equal(manager.applyMatchDecision("c1", "chip1", match(), "use_existing"), false);
    assert.equal(manager.list("c1")[0].itemId, "new1");

    manager.addFromLibrary("c1", [libPick("f1")]);
    assert.equal(manager.isOpenForMatch("c1", "chip2"), false);
    assert.equal(manager.applyMatchDecision("c1", "chip2", match(), "use_existing"), false);
  });

  test("a retried upload is not asked about again", async () => {
    const { manager, uploads } = harness();
    manager.add("c1", [pick("a.pdf")], { matchExisting: true });
    await tick();
    assert.equal(manager.takeMatchChecks("c1").length, 1);
    uploads[0].reject(new Error("boom"));
    await settle();
    manager.retry("c1", "chip1");
    await tick();
    assert.deepEqual(manager.takeMatchChecks("c1"), []);
  });
});
