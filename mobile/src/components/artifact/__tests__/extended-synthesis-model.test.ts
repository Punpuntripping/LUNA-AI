/// <reference types="node" />
import assert from "node:assert/strict";
import { describe, test } from "node:test";

import { extendedBoard, parseExtendedSynthesis, type ExtendedAngle, type ExtendedSynthesis } from "@contracts";

import {
  angleDetails,
  angleTags,
  boardCountLabel,
  childReportTarget,
  hasTrail,
  knownItemIds,
  leadRefCount,
  presentStates,
  STATE_STYLE,
} from "../extended-synthesis-model";

function synthesis(over: Record<string, unknown> = {}): ExtendedSynthesis {
  const parsed = parseExtendedSynthesis({ subtype: "extended_synthesis", ...over });
  assert.ok(parsed);
  return parsed;
}

function angle(over: Partial<ExtendedAngle> = {}): ExtendedAngle {
  return {
    id: "A1",
    kind: null,
    strength: null,
    title: "وجه",
    for_party: "",
    for_side: "unknown",
    argument: "",
    legal_question: "",
    weakness: "",
    sections: [],
    ocr_suspect: false,
    ...over,
  };
}

describe("angle cards", () => {
  test("tags in the web's order, with the opponent tag strong", () => {
    const a = angle({ kind: "attack", strength: "strong", for_side: "defendant", for_party: "المدعى عليه", ocr_suspect: true });
    assert.deepEqual(angleTags(a, "plaintiff"), [
      { text: "يطعن", strong: false },
      { text: "قوة الوجه في الملف: قوي", strong: false },
      { text: "لصالح الخصم: المدعى عليه", strong: true },
      { text: "قد يكون خطأ قراءة", strong: false },
    ]);
  });

  test("no opponent tag when either side is unknown", () => {
    assert.deepEqual(angleTags(angle({ for_side: "defendant" }), "unknown"), []);
    assert.deepEqual(angleTags(angle({ for_side: "unknown" }), "plaintiff"), []);
  });

  test("details: label + text pairs, sections joined with the Arabic comma", () => {
    const a = angle({ argument: "حجة", weakness: "ضعف", sections: ["S1", "S2"] });
    assert.deepEqual(angleDetails(a), [
      ["الحجة", "حجة"],
      ["ما يضعفه", "ضعف"],
      ["الأقسام", "S1، S2"],
    ]);
  });

  test("an undescribed angle has nothing to unfold", () => {
    assert.deepEqual(angleDetails(angle()), []);
  });
});

describe("scoreboard", () => {
  test("legend lists only the states that occur, in the legend's order", () => {
    const s = synthesis({
      angle_status: [
        { angle: "A1", status: "against" },
        { angle: "A2", status: "supported" },
        { angle: "A3", status: "against" },
      ],
    });
    const board = extendedBoard(s);
    assert.deepEqual(presentStates(board.counts), ["supported", "against"]);
    assert.equal(boardCountLabel(board.rows.length), "3 أوجه");
  });

  test("every state maps to theme status colours", () => {
    assert.deepEqual(STATE_STYLE.open, { pillBg: "warningBg", pillFg: "warningFg", bar: "warningFg" });
    assert.deepEqual(STATE_STYLE.not_researched, { pillBg: "surface3", pillFg: "textMuted", bar: "textSubtle" });
  });
});

describe("leadRefCount", () => {
  test("the loaded list wins once it has rows", () => {
    assert.equal(leadRefCount({ pending: false, count: 12 }, 9), 12);
  });

  test("loading, empty or failed → metadata.ref_count", () => {
    assert.equal(leadRefCount({ pending: true, count: 0 }, 9), 9);
    assert.equal(leadRefCount({ pending: false, count: 0 }, 9), 9);
    assert.equal(leadRefCount({ pending: false, count: 0 }, null), null);
  });
});

describe("trail", () => {
  test("empty metadata → nothing below the answer", () => {
    assert.equal(hasTrail(synthesis()), false);
  });

  test("any one section shows the trail", () => {
    assert.equal(hasTrail(synthesis({ gaps: ["ما لم يُحسم"] })), true);
    assert.equal(hasTrail(synthesis({ reports: [{ n: 1, title: "بحث" }] })), true);
  });
});

describe("child report opener", () => {
  const report = { item_id: "wi-2" };

  test("the full list decides; a truncated or loading list trusts the id", () => {
    assert.equal(knownItemIds(undefined), null);
    assert.equal(knownItemIds({ items: [{ item_id: "a" }], total: 5 }), null);
    assert.deepEqual(knownItemIds({ items: [{ item_id: "a" }], total: 1 }), new Set(["a"]));
  });

  test("offered when known (or trusted), never when gone / unpublished / no conversation", () => {
    assert.equal(childReportTarget("c1", report, null), "wi-2");
    assert.equal(childReportTarget("c1", report, new Set(["wi-2"])), "wi-2");
    assert.equal(childReportTarget("c1", report, new Set(["other"])), null);
    assert.equal(childReportTarget("c1", { item_id: null }, null), null);
    assert.equal(childReportTarget("c1", undefined, null), null);
    assert.equal(childReportTarget(null, report, null), null);
  });
});
