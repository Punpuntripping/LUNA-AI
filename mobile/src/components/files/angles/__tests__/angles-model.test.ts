/// <reference types="node" />
import assert from "node:assert/strict";
import { describe, test } from "node:test";

import { angleMapRows, type AngleMap, type AngleMapSection } from "@contracts";

import { darkColours, lightColours } from "@/theme/tokens.generated";

import { withAlpha } from "@/theme/alpha";

import {
  angleConfidenceColours,
  angleGapColour,
  angleKindColours,
  angleKindFamily,
  angleOcrSuspectColours,
  angleSideColours,
} from "../angle-style";
import {
  CELL_MAX,
  DEFAULT_FILES_VIEW,
  MIN_COLUMN,
  REVEAL_MARGIN,
  SECTIONS_SHOWN,
  angleMapHeadingText,
  cellChips,
  clientConfidence,
  clientOtherDocuments,
  diagramLayout,
  documentTitlesLine,
  gapKind,
  kindCountsShown,
  knownSectionRefs,
  revealOffset,
  rowLine,
  sectionListRows,
  sectionRowLabel,
  stackedMaps,
} from "../angles-model";

// Ports of the logic the web inlines in components/files/angles/* — same
// numbers, same rules.

function section(document: number, seq: number, extra: Partial<AngleMapSection> = {}): AngleMapSection {
  return {
    ref: `D${document}.S${seq}`,
    document,
    seq,
    what: `قسم ${seq}`,
    value: "core",
    owner_class: null,
    owner: null,
    brought_by: null,
    page_from: null,
    page_to: null,
    side: null,
    content_md: "",
    ...extra,
  };
}

function makeMap(overrides: Partial<AngleMap> = {}): AngleMap {
  return {
    map_id: "m1",
    conversation_id: "c1",
    conversation_title: "محادثة",
    message_id: "msg1",
    created_at: "2026-11-20T10:00:00Z",
    prompt_version: "angles-v5",
    client: { side: "claimant", party: "المدعي", basis: "", confidence: "clear", by_document: [] },
    documents: [
      { index: 1, item_id: "i1", title: "صحيفة الدعوى", doc_type: null, wi_seq: 1 },
      { index: 2, item_id: "i2", title: "الحكم", doc_type: null, wi_seq: 2 },
      { index: 3, item_id: "i3", title: "", doc_type: null, wi_seq: 3 },
    ],
    left_out: [],
    sections: [section(1, 2), section(1, 7), section(2, 3), section(3, 1)],
    angles: [
      {
        seq: 1,
        kind: "strengthen",
        strength: "strong",
        for_side: "claimant",
        for_party: "المدعي",
        title: "خيط",
        argument: "",
        legal_question: "",
        weakness: "",
        ocr_suspect: false,
        sections: [
          { ref: "D1.S7", side: "own" },
          { ref: "D3.S1", side: null },
          { ref: "D9.S9", side: null },
        ],
      },
    ],
    gaps: [],
    ...overrides,
  };
}

describe("diagramLayout (web AngleMapDiagram widths)", () => {
  test("phone width: narrow label column, documents share the rest", () => {
    const l = diagramLayout(360, 2);
    assert.equal(l.single, false);
    assert.equal(l.labelWidth, 118);
    assert.equal(l.columnWidth, Math.floor((360 - 118) / 2));
    assert.equal(l.width, 118 + l.columnWidth * 2);
    assert.equal(l.overflowing, false);
  });

  test("3 documents on a phone go under MIN_COLUMN → wider than the space → scroll sideways", () => {
    const l = diagramLayout(343, 3);
    assert.equal(l.columnWidth, MIN_COLUMN);
    assert.equal(l.width, 118 + 3 * MIN_COLUMN);
    assert.equal(l.overflowing, true);
  });

  test("420 px and wider: the wide label column", () => {
    assert.equal(diagramLayout(420, 2).labelWidth, 156);
    assert.equal(diagramLayout(800, 2).labelWidth, 156);
  });

  test("one document: one column taking the rest, never overflowing", () => {
    const l = diagramLayout(343, 1);
    assert.equal(l.single, true);
    assert.equal(l.columnWidth, 343 - 118);
    assert.equal(l.width, 343);
    assert.equal(l.overflowing, false);
    assert.equal(diagramLayout(343, 0).single, true);
  });

  test("not measured yet (0): never reported as overflowing", () => {
    assert.equal(diagramLayout(0, 4).overflowing, false);
  });
});

describe("rowLine", () => {
  const layout = diagramLayout(360, 3);

  test("runs from the middle of the first column reached to the middle of the last", () => {
    const row = angleMapRows(makeMap())[0];
    assert.equal(row.first, 0);
    assert.equal(row.last, 2);
    assert.deepEqual(rowLine(row, layout), {
      start: layout.labelWidth + layout.columnWidth / 2,
      width: 2 * layout.columnWidth,
    });
  });

  test("no line for a single column, a single-document map, or an angle reaching nothing", () => {
    assert.equal(rowLine({ first: 1, last: 1 }, layout), null);
    assert.equal(rowLine({ first: null, last: null }, layout), null);
    assert.equal(rowLine({ first: 0, last: 2 }, diagramLayout(360, 1)), null);
  });
});

describe("cellChips", () => {
  const nums = (n: number) => Array.from({ length: n }, (_, i) => i + 1);

  test("up to CELL_MAX + 1 numbers: all shown (never «+1»)", () => {
    assert.deepEqual(cellChips(nums(CELL_MAX + 1)), { shown: nums(CELL_MAX + 1), more: 0 });
    assert.deepEqual(cellChips([]), { shown: [], more: 0 });
  });

  test("more: the first CELL_MAX, then «+n» for the rest", () => {
    const { shown, more } = cellChips(nums(10));
    assert.deepEqual(shown, nums(CELL_MAX));
    assert.equal(more, 10 - CELL_MAX);
  });
});

describe("section lists", () => {
  test("dangling refs are dropped, order kept", () => {
    const map = makeMap();
    assert.deepEqual(
      knownSectionRefs(map, map.angles[0].sections).map((r) => r.ref),
      ["D1.S7", "D3.S1"],
    );
  });

  test("SECTIONS_SHOWN rows, then «عرض الكل»", () => {
    const known = Array.from({ length: SECTIONS_SHOWN + 2 }, (_, i) => i);
    assert.equal(sectionListRows(known, false).shown.length, SECTIONS_SHOWN);
    assert.equal(sectionListRows(known, false).toggle, true);
    assert.equal(sectionListRows(known, true).shown.length, SECTIONS_SHOWN + 2);
    assert.equal(sectionListRows(known.slice(0, SECTIONS_SHOWN), false).toggle, false);
  });

  test("a row names its document only on a map of 2+ documents", () => {
    assert.equal(sectionRowLabel(section(2, 7), true), "المستند 2 · القسم 7");
    assert.equal(sectionRowLabel(section(2, 7), false), "القسم 7");
  });
});

describe("client box and gaps", () => {
  test("confidence: anything but clear / likely reads unclear", () => {
    assert.equal(clientConfidence("clear"), "clear");
    assert.equal(clientConfidence("likely"), "likely");
    assert.equal(clientConfidence("unclear"), "unclear");
    assert.equal(clientConfidence(""), "unclear");
    assert.equal(clientConfidence(undefined), "unclear");
  });

  test("«صفته في المستندات الأخرى»: only the map's own documents, only with 2+ documents", () => {
    const by_document = [
      { document: 2, side: "respondent", party: "المستأنف" },
      { document: 7, side: "x", party: "غائب" },
    ];
    const map = makeMap({ client: { ...makeMap().client, by_document } });
    assert.deepEqual(clientOtherDocuments(map), [{ document: 2, text: "المستند 2: المستأنف" }]);
    assert.deepEqual(clientOtherDocuments({ ...map, documents: map.documents.slice(0, 1) }), []);
  });

  test("gap kind: unknown reads missing", () => {
    assert.equal(gapKind("contradiction"), "contradiction");
    assert.equal(gapKind("unanswered"), "unanswered");
    assert.equal(gapKind("missing"), "missing");
    assert.equal(gapKind("other"), "missing");
  });
});

describe("headings and list rows", () => {
  const now = new Date(2026, 10, 21, 12, 0, 0);

  test("«رسالة أمس · 3 ملفات · خيطان» — Latin digits, empty parts dropped", () => {
    const map = makeMap({ created_at: new Date(2026, 10, 20, 9, 0, 0).toISOString() });
    assert.equal(angleMapHeadingText(map, 2, now), "رسالة أمس · 3 ملفات · خيطان");
    assert.equal(angleMapHeadingText({ ...map, created_at: "nope", documents: [] }, 0, now), "رسالة");
    assert.doesNotMatch(angleMapHeadingText(map, 11, now), /[٠-٩۰-۹]/);
  });

  test("document titles line skips untitled documents", () => {
    assert.equal(documentTitlesLine(makeMap()), "صحيفة الدعوى · الحكم");
  });

  test("kind counts: only kinds with angles, in kind order", () => {
    assert.deepEqual(kindCountsShown({ answer: 2, strengthen: 0, attack: 1 }), [
      { kind: "attack", count: 1 },
      { kind: "answer", count: 2 },
    ]);
    assert.deepEqual(kindCountsShown({}), []);
  });

  test("the switch opens on «الملفات»", () => {
    assert.equal(DEFAULT_FILES_VIEW, "files");
  });
});

describe("stackedMaps (web PaneFilesTab)", () => {
  test("loading → null placeholder, failed → left out", () => {
    const { maps, allFailed } = stackedMaps([
      { isError: false, data: "a" },
      { isError: false, data: undefined },
      { isError: true, data: undefined },
    ]);
    assert.deepEqual(maps, ["a", null]);
    assert.equal(allFailed, false);
  });

  test("every one failed → allFailed; nothing asked → not failed", () => {
    assert.equal(stackedMaps([{ isError: true }, { isError: true }]).allFailed, true);
    assert.deepEqual(stackedMaps([]), { maps: [], allFailed: false });
  });
});

describe("revealOffset", () => {
  test("puts the node REVEAL_MARGIN below the viewport top, never above 0", () => {
    assert.equal(revealOffset(500, 0), 500 - REVEAL_MARGIN);
    assert.equal(revealOffset(5, 300), 0);
  });

  test("onlyIfAbove: leaves the scroll alone while the node's top is in or below the viewport", () => {
    assert.equal(revealOffset(500, 200, REVEAL_MARGIN, true), null);
    assert.equal(revealOffset(100, 200, REVEAL_MARGIN, true), 100 - REVEAL_MARGIN);
    assert.equal(revealOffset(Number.NaN, 0), null);
  });
});

describe("angle-style (web angle-style.ts → thread tokens)", () => {
  test("يقوّي = mauve, يطعن = soft mauve, يجب الرد = sky", () => {
    const s = angleKindColours(lightColours, "strengthen");
    assert.equal(s.solidBg, lightColours.threadMauveSolid);
    assert.equal(s.solidFg, lightColours.threadMauveSolidFg);
    assert.equal(s.softBg, lightColours.threadMauveTint);
    assert.equal(s.softFg, lightColours.threadMauveInk);
    assert.equal(s.text, lightColours.threadMauveInk);
    assert.equal(s.line, lightColours.threadMauveLine);
    assert.equal(s.ring, withAlpha(lightColours.threadMauveLine, 0.6));
    assert.equal(s.chipBorder, withAlpha(lightColours.threadMauveLine, 0.45));

    const a = angleKindColours(lightColours, "attack");
    assert.equal(a.solidBg, lightColours.threadMauveSoftSolid);
    assert.equal(a.text, lightColours.threadMauveSoftInk);
    assert.equal(a.line, lightColours.threadMauveSoftLine);
    assert.equal(a.ring, withAlpha(lightColours.threadMauveSoftLine, 0.7));
    assert.equal(a.chipBorder, withAlpha(lightColours.threadMauveSoftLine, 0.6));

    const d = angleKindColours(darkColours, "answer");
    assert.equal(d.solidBg, darkColours.threadSkySolid);
    assert.equal(d.softBg, darkColours.threadSkyTint);
    assert.equal(d.text, darkColours.threadSkyInk);
    assert.equal(d.line, darkColours.threadSkyLine);
    assert.equal(angleKindFamily("answer"), "sky");
  });

  test("no status traffic-light colour is left in the mapping", () => {
    const status = new Set(
      [lightColours, darkColours].flatMap((p) => [p.successFg, p.successBg, p.errorFg, p.errorBg, p.warningFg, p.warningBg, p.infoFg, p.infoBg]),
    );
    for (const pal of [lightColours, darkColours]) {
      for (const k of ["strengthen", "attack", "answer"] as const) {
        const c = angleKindColours(pal, k);
        for (const v of [c.solidBg, c.solidFg, c.softBg, c.softFg, c.text, c.line]) assert.ok(!status.has(v), `${k}: ${v}`);
      }
    }
  });

  test("sides: الموكّل mauve, الخصم sky, محايد neutral", () => {
    assert.deepEqual(angleSideColours(lightColours, "own"), { bg: lightColours.threadMauveTint, fg: lightColours.threadMauveInk });
    assert.deepEqual(angleSideColours(darkColours, "opp"), { bg: darkColours.threadSkyTint, fg: darkColours.threadSkyInk });
    assert.deepEqual(angleSideColours(darkColours, "neutral"), { bg: darkColours.surface2, fg: darkColours.textMuted });
  });

  test("every gap is sky; confidence: واضح mauve, the rest neutral; OCR doubt neutral", () => {
    for (const k of ["contradiction", "missing", "unanswered"] as const) {
      assert.equal(angleGapColour(lightColours, k), lightColours.threadSkyInk);
    }
    assert.deepEqual(angleConfidenceColours(lightColours, "clear"), {
      border: withAlpha(lightColours.threadMauveLine, 0.5),
      fg: lightColours.threadMauveInk,
    });
    assert.deepEqual(angleConfidenceColours(darkColours, "likely"), { border: darkColours.borderStrong, fg: darkColours.textSecondary });
    assert.deepEqual(angleConfidenceColours(lightColours, "unclear"), { border: lightColours.borderStrong, fg: lightColours.textSecondary });
    assert.deepEqual(angleOcrSuspectColours(darkColours), { bg: darkColours.surface2, fg: darkColours.textSecondary });
  });
});
