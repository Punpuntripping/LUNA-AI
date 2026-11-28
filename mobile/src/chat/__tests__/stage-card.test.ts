/// <reference types="node" />
import assert from "node:assert/strict";
import { describe, test } from "node:test";

import { CELL_PADDING_X, CHECK_RESERVE_PX, formatStageElapsed, stageRows, tightCells } from "../stage-card";

// The live stage card's pure rules (web StageCard.tsx: the 6-column grid, the
// one-word decision, `formatElapsedAr`).

describe("stageRows", () => {
  const cell = (key: string, span: 2 | 3) => ({ key, span });

  test("deep search: three narrow cells then two wide ones (3 + 2)", () => {
    const rows = stageRows([cell("a", 2), cell("b", 2), cell("c", 2), cell("d", 3), cell("e", 3)]);
    assert.deepEqual(
      rows.map((r) => r.map((c) => c.key)),
      [["a", "b", "c"], ["d", "e"]],
    );
  });

  test("«بحث شامل»: six narrow cells (3 + 3)", () => {
    const rows = stageRows(["a", "b", "c", "d", "e", "f"].map((k) => cell(k, 2)));
    assert.deepEqual(
      rows.map((r) => r.length),
      [3, 3],
    );
  });

  test("a cell that would overflow the row starts the next one", () => {
    const rows = stageRows([cell("a", 2), cell("b", 2), cell("c", 3), cell("d", 3)]);
    assert.deepEqual(
      rows.map((r) => r.map((c) => c.key)),
      [["a", "b"], ["c", "d"]],
    );
    assert.deepEqual(stageRows([]), []);
  });
});

describe("tightCells", () => {
  const room = (probe: number) => probe + 2 * CELL_PADDING_X + CHECK_RESERVE_PX;

  test("unknown until every cell has both measurements", () => {
    assert.equal(tightCells(["a", "b"], {}), null);
    assert.equal(tightCells(["a", "b"], { a: { cell: 100, probe: 10 } }), null);
    assert.equal(tightCells(["a", "b"], { a: { cell: 100, probe: 10 }, b: { cell: 100 } }), null);
  });

  test("full names when every label fits beside the ✓ reserve", () => {
    assert.equal(tightCells(["a", "b"], { a: { cell: room(60), probe: 60 }, b: { cell: 200, probe: 40 } }), false);
  });

  test("one label that does not fit → every cell goes one word", () => {
    assert.equal(tightCells(["a", "b"], { a: { cell: room(60), probe: 60.5 }, b: { cell: 200, probe: 40 } }), true);
  });

  test("measurements of cells no longer shown are ignored", () => {
    assert.equal(tightCells(["b"], { a: { cell: 10, probe: 500 }, b: { cell: 200, probe: 40 } }), false);
  });
});

describe("formatStageElapsed", () => {
  test("mm:ss in Latin digits, like the web's formatElapsedAr", () => {
    assert.equal(formatStageElapsed(0), "00:00");
    assert.equal(formatStageElapsed(110_400), "01:50");
    assert.equal(formatStageElapsed(10 * 60_000 + 5_000), "10:05");
    assert.equal(formatStageElapsed(-5), "00:00");
    assert.doesNotMatch(formatStageElapsed(3_599_000), /[٠-٩۰-۹]/);
  });
});
