/// <reference types="node" />
import assert from "node:assert/strict";
import { describe, test } from "node:test";

import { appendReferencesForCopy, type FileRefRow } from "@contracts";

import {
  bodyCitesFiles,
  fileRefChipMetrics,
  fileRefListLine,
  fileRefRowFor,
  fileRefSheetBody,
  fileRefSheetMeta,
  fileRefSheetTitle,
  indexFileRefs,
  listedFileRefs,
} from "../file-refs-model";

function row(over: Partial<FileRefRow> = {}): FileRefRow {
  return {
    n: 1,
    ref_id: "F1.S7",
    wi_seq: 1,
    section_seq: 7,
    page_from: 3,
    page_to: 4,
    doc_title: "الحكم المرفق",
    what: "أسباب الحكم",
    owner: "المحكمة",
    brought_by: "المدعي",
    available: true,
    ...over,
  };
}

const SECTION = row();
const WHOLE = row({ n: 2, ref_id: "F2", wi_seq: 2, section_seq: null, page_from: null, page_to: null, doc_title: "العقد", what: "" });

describe("index / lookup", () => {
  test("a tag's ref (canonical or as written) finds its row; unknown → null", () => {
    const index = indexFileRefs([SECTION, WHOLE]);
    assert.equal(fileRefRowFor(index, "F1.S7"), SECTION);
    assert.equal(fileRefRowFor(index, "[f-1-s07]"), SECTION);
    assert.equal(fileRefRowFor(index, "F2"), WHOLE);
    assert.equal(fileRefRowFor(index, "F9.S1"), null);
    assert.equal(fileRefRowFor(index, null), null);
  });
});

describe("listedFileRefs", () => {
  test("an open report lists every row", () => {
    assert.deepEqual(listedFileRefs([SECTION, WHOLE], false, ""), [SECTION, WHOLE]);
  });

  test("a preview-locked report lists only what its visible part cites", () => {
    assert.deepEqual(listedFileRefs([SECTION, WHOLE], true, "نص مرئي [F2] فقط"), [WHOLE]);
    assert.deepEqual(listedFileRefs([SECTION, WHOLE], true, "بلا وسوم"), []);
  });
});

describe("«من مستنداتك» line", () => {
  test("a section: «what — document» + pages", () => {
    assert.deepEqual(fileRefListLine(SECTION), { text: "أسباب الحكم — الحكم المرفق", pages: "ص 3–4" });
  });

  test("a section with no description or document title", () => {
    assert.deepEqual(fileRefListLine(row({ what: "", doc_title: "", page_from: 5, page_to: 5 })), {
      text: "القسم 7",
      pages: "ص 5",
    });
  });

  test("a whole document reads as its title (or «المستند كاملًا»)", () => {
    assert.deepEqual(fileRefListLine(WHOLE), { text: "العقد", pages: "" });
    assert.equal(fileRefListLine({ ...WHOLE, doc_title: "" }).text, "المستند كاملًا");
  });
});

describe("section sheet", () => {
  test("title: the section's description, else «القسم n»; a whole document its title", () => {
    assert.equal(fileRefSheetTitle(SECTION), "أسباب الحكم");
    assert.equal(fileRefSheetTitle(row({ what: "" })), "القسم 7");
    assert.equal(fileRefSheetTitle(WHOLE), "العقد");
  });

  test("meta line in the web's order", () => {
    assert.deepEqual(fileRefSheetMeta(SECTION), [
      "الحكم المرفق",
      "القسم 7",
      "ص 3–4",
      "صاحب القسم: المحكمة",
      "قدّمه: المدعي",
    ]);
    assert.deepEqual(fileRefSheetMeta({ ...WHOLE, owner: "", brought_by: "" }), ["المستند كاملًا"]);
  });

  test("body: gone wins, then loading, error, text, empty", () => {
    assert.equal(fileRefSheetBody({ gone: true, loading: true, error: true, text: "x" }), "gone");
    assert.equal(fileRefSheetBody({ gone: false, loading: true, error: false, text: "" }), "loading");
    assert.equal(fileRefSheetBody({ gone: false, loading: false, error: true, text: "" }), "error");
    assert.equal(fileRefSheetBody({ gone: false, loading: false, error: false, text: "نص" }), "text");
    assert.equal(fileRefSheetBody({ gone: false, loading: false, error: false, text: "" }), "empty");
  });
});

describe("chip metrics", () => {
  test("default size: a 22pt square lowered to centre on the line", () => {
    assert.deepEqual(fileRefChipMetrics(1, 1), { lineHeight: 18, height: 22, drop: 7 });
  });

  test("grows with «إعدادات الخط» and the OS text size", () => {
    const big = fileRefChipMetrics(1.2, 1.3);
    assert.ok(big.height > 22);
    assert.ok(big.drop >= 7);
    assert.equal(big.lineHeight, Math.round(18 * 1.2));
  });
});

describe("copy text (web AgentSearchViewer → appendReferencesForCopy)", () => {
  test("tags with a row copy as «(القسم 7 من …)»; one with no row is dropped", () => {
    assert.equal(
      appendReferencesForCopy("نص [F1·S7] و[F9] و[F2].", [], [SECTION, WHOLE]),
      "نص (القسم 7 من الحكم المرفق) و و(العقد).",
    );
  });

  test("rows still loading ([]) drop every tag, as on the web", () => {
    assert.equal(appendReferencesForCopy("نص [F1·S7].", [], []), "نص.");
  });
});

describe("bodyCitesFiles (web hasFileRefTag)", () => {
  test("a file tag anywhere in the body; a library [n] or no bracket is not one", () => {
    assert.equal(bodyCitesFiles("نص [F3·S7] آخر"), true);
    assert.equal(bodyCitesFiles("انظر [F2]."), true);
    assert.equal(bodyCitesFiles("أ [f-1-s07]"), true);
    assert.equal(bodyCitesFiles("المادة 77 [3] و[4,17]"), false);
    assert.equal(bodyCitesFiles("بلا أقواس"), false);
    assert.equal(bodyCitesFiles(""), false);
    assert.equal(bodyCitesFiles(null), false);
    assert.equal(bodyCitesFiles(undefined), false);
  });

  test("stateless across calls (no global lastIndex)", () => {
    for (let i = 0; i < 3; i++) assert.equal(bodyCitesFiles("[F3·S7]"), true);
  });
});
