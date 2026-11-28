/// <reference types="node" />
import assert from "node:assert/strict";
import { describe, test } from "node:test";

import {
  arrangeLibraryFiles,
  FILE_DOC_TYPES,
  fileTypeChips,
  groupSectionsByDocument,
  type FileSection,
  type LibraryFile,
  type WorkspaceItem,
  type WorkspaceItemKind,
} from "@contracts";

import { FILE_FAMILY_STYLES, FILE_TYPE_ICONS, fileFamilyStyle, fileTypeIcon, ownerTagStyle } from "../file-type-style";
import {
  activeOwnerKey,
  activeTypeFilter,
  allSectionsExpanded,
  fileFormatLabel,
  librarySubtitle,
  libraryRows,
  paneSplit,
  sectionListRows,
  sectionTitle,
  stackedAngleMaps,
  tabA11yLabel,
  textBlocks,
  toggleAllSections,
  toggleSection,
} from "../files-model";

let n = 0;
function libFile(over: Partial<LibraryFile> = {}): LibraryFile {
  n += 1;
  return {
    item_id: `f${n}`,
    title: `ملف ${n}`,
    filename: null,
    mime_type: "application/pdf",
    doc_type: null,
    summary_preview: "",
    page_count: null,
    chars: 100,
    has_sections: false,
    original_available: true,
    conversation_id: "c",
    wi_seq: n,
    copies: 1,
    created_at: `2026-11-${String(10 + (n % 15)).padStart(2, "0")}T10:00:00Z`,
    ...over,
  };
}

function wi(kind: WorkspaceItemKind, over: Partial<WorkspaceItem> = {}): WorkspaceItem {
  n += 1;
  return {
    item_id: `i${n}`,
    user_id: "u",
    conversation_id: "c",
    case_id: null,
    wi_seq: n,
    agent_family: null,
    kind,
    created_by: "agent",
    title: `t${n}`,
    content_md: null,
    storage_path: null,
    document_id: null,
    is_visible: true,
    feedback: null,
    metadata: {},
    created_at: "2026-11-20T10:00:00Z",
    updated_at: "2026-11-20T10:00:00Z",
    ...over,
  };
}

function section(seq: number, over: Partial<FileSection> = {}): FileSection {
  return {
    seq,
    what: `قسم ${seq}`,
    is_metadata: false,
    page_from: null,
    page_to: null,
    document_index: null,
    content_md: `نص القسم ${seq}`,
    ...over,
  };
}

describe("/files list (web FilesPage / FileDocCard)", () => {
  test("format label of an untyped file: PDF, image, else nothing", () => {
    assert.equal(fileFormatLabel("application/pdf"), "PDF");
    assert.equal(fileFormatLabel("image/jpeg"), "صورة");
    assert.equal(fileFormatLabel("application/msword"), null);
    assert.equal(fileFormatLabel(null), null);
  });

  test("subtitle: the count (the larger of total and the rows) + suffix, else the empty line", () => {
    assert.equal(librarySubtitle(0, 0), "الملفات التي ترسلها في محادثاتك تُجمع هنا.");
    assert.equal(librarySubtitle(3, 3), "3 ملفات من محادثاتك");
    assert.equal(librarySubtitle(2, 120), "120 ملفًا من محادثاتك");
    assert.equal(librarySubtitle(1, undefined), "ملف واحد من محادثاتك");
  });

  test("a chip whose last file left falls back to «الكل»", () => {
    const chips = fileTypeChips([libFile({ doc_type: "judgment" }), libFile({ doc_type: "contract" })]);
    assert.equal(activeTypeFilter("judgment", chips), "judgment");
    assert.equal(activeTypeFilter("memo", chips), "all");
    assert.equal(activeTypeFilter("all", []), "all");
  });

  test("flat layout → one card row per file, newest first", () => {
    const files = [libFile({ created_at: "2026-11-01T00:00:00Z" }), libFile({ created_at: "2026-11-05T00:00:00Z" })];
    const rows = libraryRows(arrangeLibraryFiles(files));
    assert.deepEqual(
      rows.map((r) => r.type),
      ["card", "card"],
    );
    assert.equal(rows[0].type === "card" && rows[0].file.item_id, files[1].item_id);
  });

  test("grouped layout (> 6 files, 2+ types) → a heading row per type before its cards; the first heading flagged", () => {
    const files = [
      ...Array.from({ length: 4 }, () => libFile({ doc_type: "judgment" })),
      ...Array.from({ length: 3 }, () => libFile({ doc_type: "contract" })),
    ];
    const rows = libraryRows(arrangeLibraryFiles(files));
    const groups = rows.filter((r) => r.type === "group");
    assert.equal(groups.length, 2);
    assert.equal(rows[0].type, "group");
    assert.equal(rows[0].type === "group" && rows[0].first, true);
    assert.equal(rows[0].type === "group" && rows[0].count, 4);
    assert.equal(groups[1].type === "group" && groups[1].first, false);
    assert.equal(rows.length, 9);
  });
});

describe("pane tabs (web WorkspacePane)", () => {
  test("attachments under «الملفات», everything else under «العناصر»", () => {
    const items = [wi("attachment"), wi("note"), wi("pinned_texts"), wi("agent_search"), wi("attachment")];
    const off = paneSplit(items, false);
    assert.deepEqual(
      off.fileItems.map((i) => i.kind),
      ["attachment", "attachment"],
    );
    assert.deepEqual(
      off.otherItems.map((i) => i.kind),
      ["note", "pinned_texts", "agent_search"],
    );
    assert.equal(off.pinnedItems.length, 0);
  });

  test("with «الإحالات» on, the pinned-texts card moves to «الملفات» (above the files)", () => {
    const items = [wi("attachment"), wi("pinned_texts"), wi("note")];
    const on = paneSplit(items, true);
    assert.deepEqual(
      on.otherItems.map((i) => i.kind),
      ["note"],
    );
    assert.deepEqual(
      on.pinnedItems.map((i) => i.kind),
      ["pinned_texts"],
    );
    assert.equal(on.fileItems.length, 1);
  });

  test("tab label with its count for screen readers; none while unknown", () => {
    assert.equal(tabA11yLabel("الملفات", 3), "الملفات (3)");
    assert.equal(tabA11yLabel("العناصر", undefined), "العناصر");
  });

  test("«الخيوط» stack: loading = null, failed left out, all failed flagged", () => {
    assert.deepEqual(stackedAngleMaps([{ isError: false, data: "a" }, { isError: true }, { isError: false }]), {
      maps: ["a", null],
      allFailed: false,
    });
    assert.deepEqual(stackedAngleMaps([{ isError: true }, { isError: true }]), { maps: [], allFailed: true });
    assert.deepEqual(stackedAngleMaps([]), { maps: [], allFailed: false });
  });
});

describe("an opened file (web FileSections)", () => {
  test("row title: `what`, else «القسم n»", () => {
    assert.equal(sectionTitle({ what: "  وقائع الدعوى ", seq: 2 }), "وقائع الدعوى");
    assert.equal(sectionTitle({ what: " ", seq: 7 }), "القسم 7");
  });

  test("an owner key no longer offered reads as «الكل»", () => {
    const groups = [{ key: "claimant", label: "المدعي", count: 2 }];
    assert.equal(activeOwnerKey("claimant", groups), "claimant");
    assert.equal(activeOwnerKey("court", groups), null);
    assert.equal(activeOwnerKey(null, groups), null);
  });

  test("toggle one, expand all, collapse all", () => {
    const visible = [section(1), section(2), section(3)];
    let expanded: ReadonlySet<number> = new Set();
    expanded = toggleSection(expanded, 2);
    assert.deepEqual([...expanded], [2]);
    assert.equal(allSectionsExpanded(visible, expanded), false);
    expanded = toggleAllSections(visible, expanded);
    assert.deepEqual([...expanded].sort(), [1, 2, 3]);
    assert.equal(allSectionsExpanded(visible, expanded), true);
    expanded = toggleAllSections(visible, expanded);
    assert.equal(expanded.size, 0);
    expanded = toggleSection(toggleSection(expanded, 1), 1);
    assert.equal(expanded.size, 0);
    assert.equal(allSectionsExpanded([], new Set([1])), false);
  });

  test("text blocks drop OCR image placeholders; blank → none", () => {
    assert.deepEqual(textBlocks("![img-0.jpeg](img-0.jpeg)\n\n  "), []);
    assert.deepEqual(textBlocks(null), []);
    assert.deepEqual(textBlocks("فقرة\n\n![img-1.jpeg](img-1.jpeg)"), ["فقرة"]);
    const long = Array.from({ length: 30 }, (_, i) => `فقرة ${i} ${"نص ".repeat(80)}`).join("\n\n");
    assert.ok(textBlocks(long).length > 1);
  });

  test("closed sections: one boxed header row each, box edges on the first and last", () => {
    const runs = groupSectionsByDocument([section(1), section(2), section(3)], []);
    const rows = sectionListRows(runs, new Set());
    assert.deepEqual(
      rows.map((r) => r.type),
      ["head", "head", "head"],
    );
    const flags = rows.map((r) => (r.type === "head" ? [r.boxStart, r.boxEnd] : null));
    assert.deepEqual(flags, [
      [true, false],
      [false, false],
      [false, true],
    ]);
  });

  test("an open section adds its text blocks then its «الإحالات»; the box closes after them", () => {
    const pins = [{ article_id: "a1", title: "المادة 77 من نظام العمل", text: "نص" }];
    const runs = groupSectionsByDocument([section(1), section(2, { pinned_texts: pins })], []);
    const rows = sectionListRows(runs, new Set([2]));
    assert.deepEqual(
      rows.map((r) => r.type),
      ["head", "head", "body", "pins"],
    );
    const head2 = rows[1];
    assert.ok(head2.type === "head" && head2.expanded && !head2.boxEnd);
    const body = rows[2];
    assert.ok(body.type === "body" && body.bodyStart && !body.bodyEnd && !body.boxEnd && body.text === "نص القسم 2");
    const pinRow = rows[3];
    assert.ok(pinRow.type === "pins" && pinRow.boxEnd && pinRow.pins.length === 1);
  });

  test("an open section with no text says so (text null) and still closes the box", () => {
    const runs = groupSectionsByDocument([section(1, { content_md: "![img-0.jpeg](img-0.jpeg)" })], []);
    const rows = sectionListRows(runs, new Set([1]));
    assert.equal(rows.length, 2);
    const body = rows[1];
    assert.ok(body.type === "body" && body.text === null && body.bodyStart && body.bodyEnd && body.boxEnd);
  });

  test("several documents: a heading per document run, a gap between runs, keys unique", () => {
    const documents = [{ name: "صحيفة الدعوى" }, { name: "" }];
    const runs = groupSectionsByDocument(
      [section(1, { document_index: 0 }), section(2, { document_index: 1 }), section(3, { document_index: 1 })],
      documents,
    );
    const rows = sectionListRows(runs, new Set([1, 3]));
    assert.deepEqual(
      rows.map((r) => r.type),
      ["doc", "head", "body", "doc", "head", "head", "body"],
    );
    assert.ok(rows[0].type === "doc" && rows[0].heading === "صحيفة الدعوى" && !rows[0].runGap);
    assert.ok(rows[3].type === "doc" && rows[3].heading === "المستند 2" && rows[3].runGap);
    // The run's box closes on the last row of its last section.
    assert.ok(rows[2].type === "body" && rows[2].boxEnd);
    assert.ok(rows[6].type === "body" && rows[6].boxEnd);
    assert.ok(rows[5].type === "head" && !rows[5].boxEnd);
    assert.equal(new Set(rows.map((r) => r.key)).size, rows.length);
  });
});

describe("file type identity (web file-type-style)", () => {
  test("every type has a glyph and a family style; unknown → the plain «أخرى» look", () => {
    for (const type of FILE_DOC_TYPES) {
      assert.ok(FILE_TYPE_ICONS[type], type);
      assert.ok(fileFamilyStyle(type), type);
    }
    assert.equal(fileTypeIcon("nonsense"), FILE_TYPE_ICONS.other);
    assert.equal(fileTypeIcon(null), FILE_TYPE_ICONS.other);
    assert.equal(fileFamilyStyle(null), FILE_FAMILY_STYLES.general);
  });

  test("families: court = primary, records = info, money = warning", () => {
    assert.equal(fileFamilyStyle("judgment").tileFg.colour, "primary");
    assert.equal(fileFamilyStyle("contract").tileBg.colour, "infoBg");
    assert.equal(fileFamilyStyle("financial").tileBg.colour, "warningBg");
    assert.ok(fileFamilyStyle("other").tileBorder);
  });

  test("owner tag tints: claimant side, respondent side, official, outline for the rest", () => {
    assert.equal(ownerTagStyle("claimant").fg.colour, "primary");
    assert.equal(ownerTagStyle("respondent").bg.colour, "infoBg");
    assert.equal(ownerTagStyle("court").bg.colour, "surface2");
    assert.ok(ownerTagStyle("witness").border);
    assert.ok(ownerTagStyle(null).border);
  });
});
