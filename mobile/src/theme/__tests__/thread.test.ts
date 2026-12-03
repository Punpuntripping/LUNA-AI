/// <reference types="node" />
import assert from "node:assert/strict";
import { describe, test } from "node:test";

import { THREAD_FAMILIES, threadColours } from "../thread";
import { darkColours, lightColours } from "../tokens.generated";

// The web's globals.css `--thread-*` values (d7c0027 + the dark depth pass
// 02ff7cd): the generator must carry them as they are, light and dark.
describe("threadColours", () => {
  test("light = the web's :root values", () => {
    assert.deepEqual(threadColours(lightColours, "mauve"), {
      tint: "#EFEBF4",
      ink: "#3D324A",
      line: "#7A6E8E",
      solid: "#4C4158",
      solidFg: "#FCF8F2",
    });
    assert.deepEqual(threadColours(lightColours, "sky"), {
      tint: "#E5EDF6",
      ink: "#1E394E",
      line: "#6F8BA3",
      solid: "#3F576C",
      solidFg: "#FCF8F2",
    });
    assert.equal(threadColours(lightColours, "mauve-soft").line, "#B3AAC2");
    assert.equal(threadColours(lightColours, "sky-soft").line, "#A9BCCD");
  });

  test("dark = the web's .dark values (solid, not translucent)", () => {
    assert.deepEqual(threadColours(darkColours, "mauve"), {
      tint: "#382B47",
      ink: "#DFD3EE",
      line: "#9582AC",
      solid: "#B5A0CE",
      solidFg: "#120C19",
    });
    assert.deepEqual(threadColours(darkColours, "sky"), {
      tint: "#1C3447",
      ink: "#C7DCEF",
      line: "#6F90AD",
      solid: "#8CAFCF",
      solidFg: "#071019",
    });
    assert.equal(threadColours(darkColours, "mauve-soft").solid, "#564965");
    assert.equal(threadColours(darkColours, "sky-soft").solid, "#3D5265");
  });

  test("every family resolves to five 6-digit hex colours in both themes", () => {
    for (const pal of [lightColours, darkColours]) {
      for (const f of THREAD_FAMILIES) {
        const c = threadColours(pal, f);
        for (const v of Object.values(c)) assert.match(v, /^#[0-9A-F]{6}$/);
      }
    }
  });
});
