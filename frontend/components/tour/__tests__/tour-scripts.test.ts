import assert from "node:assert/strict";
import { test } from "node:test";

import {
  SHAMIL_FILE_CHIP_SECTION,
  SHAMIL_TOUR_STEPS,
  TOUR_ANCHOR_IDS,
  TOUR_ARIA_LABEL,
  TOUR_READY_ANCHOR,
  TOUR_SCRIPTS,
  TOUR_STEPS,
  TOUR_STEP_COUNT,
  TOUR_UI,
  stallAdvances,
  tourScriptFor,
  type TourAnchorId,
  type TourStep,
} from "../tour-content";
import { conversationDemoKey } from "../../../lib/contracts/conversations";

/**
 * The two coach-mark scripts (shamil_demo_tour.md): which one a conversation
 * gets, that the original is untouched, and the «البحث الشامل» script's
 * contract with the components (anchors, beats, copy).
 *
 * Run:  cd frontend && npx tsx --test components/tour/__tests__/*.test.ts
 */

const ANCHORS = new Set<string>(TOUR_ANCHOR_IDS);
const ARABIC_INDIC = /[\u0660-\u0669\u06F0-\u06F9]/;

function scriptForRow(row: { is_demo?: boolean; demo_key?: unknown } | null) {
  return tourScriptFor(
    conversationDemoKey(row as Parameters<typeof conversationDemoKey>[0]),
  );
}

function stepAnchors(step: TourStep): TourAnchorId[] {
  return step.fallbackClick ? [...step.anchors, step.fallbackClick] : [...step.anchors];
}

// --- script selection ------------------------------------------------------

test("demo_key picks the script", () => {
  assert.equal(scriptForRow({ is_demo: true, demo_key: "shamil" }), SHAMIL_TOUR_STEPS);
  assert.equal(scriptForRow({ is_demo: true, demo_key: "workspace" }), TOUR_STEPS);
});

test("a demo row from a backend without demo_key gets the original script", () => {
  assert.equal(scriptForRow({ is_demo: true }), TOUR_STEPS);
  assert.equal(scriptForRow({ is_demo: true, demo_key: null }), TOUR_STEPS);
  assert.equal(scriptForRow({ is_demo: true, demo_key: "something-new" }), TOUR_STEPS);
});

test("an ordinary conversation gets no script, whatever demo_key says", () => {
  assert.equal(scriptForRow({ is_demo: false, demo_key: "shamil" }), null);
  assert.equal(scriptForRow({ demo_key: "shamil" }), null);
  assert.equal(scriptForRow({}), null);
  assert.equal(scriptForRow(null), null);
  assert.equal(tourScriptFor(undefined), null);
});

test("the two scripts never share a step", () => {
  assert.notEqual(TOUR_SCRIPTS.workspace, TOUR_SCRIPTS.shamil);
  const original = new Set(TOUR_STEPS.map((s) => s.key));
  for (const step of SHAMIL_TOUR_STEPS) assert.ok(!original.has(step.key), step.key);
});

// --- the original script is unchanged ---------------------------------------

test("«جولة المخرجات» is still the same five steps", () => {
  assert.equal(TOUR_SCRIPTS.workspace, TOUR_STEPS);
  assert.equal(TOUR_STEP_COUNT, 5);
  assert.deepEqual(
    TOUR_STEPS.map((s) => [s.key, s.anchors.join("+"), s.stage, s.onEnter ?? null]),
    [
      ["artifact-chip", "artifact-chip", "chat", null],
      ["wi-body", "wi-body", "workspace", null],
      ["citation-6", "citation-6", "workspace", null],
      ["source-body", "source-dialog", "workspace", null],
      ["composer-add", "composer-add", "chat", "return-to-chat"],
    ],
  );
  // It never uses the new step options.
  for (const step of TOUR_STEPS) assert.equal(step.scrollBlock, undefined, step.key);
  assert.equal(TOUR_READY_ANCHOR.workspace, "artifact-chip");
  assert.equal(TOUR_UI.ariaLabel, "جولة المخرجات");
});

// --- anchors ------------------------------------------------------------------

test("TOUR_ANCHOR_IDS has no duplicates", () => {
  assert.equal(ANCHORS.size, TOUR_ANCHOR_IDS.length);
});

test("every anchor a step frames or clicks is a declared anchor (both scripts)", () => {
  for (const step of [...TOUR_STEPS, ...SHAMIL_TOUR_STEPS]) {
    for (const id of stepAnchors(step)) assert.ok(ANCHORS.has(id), `${step.key} → ${id}`);
  }
  for (const id of Object.values(TOUR_READY_ANCHOR)) assert.ok(ANCHORS.has(id), id);
});

test("every «البحث الشامل» anchor is listed", () => {
  for (const id of [
    "shamil-sections",
    "shamil-threads",
    "shamil-plan-card",
    "shamil-board",
    "shamil-file-chip",
    "file-ref-dialog",
    "composer-add",
  ]) {
    assert.ok(ANCHORS.has(id), id);
  }
  assert.equal(TOUR_READY_ANCHOR.shamil, "shamil-plan-card");
});

// --- the «البحث الشامل» script ------------------------------------------------

test("«البحث الشامل» is six steps, in the spec's order, on the spec's anchors", () => {
  assert.deepEqual(
    SHAMIL_TOUR_STEPS.map((s) => [s.key, s.anchors.join("+"), s.stage, s.onEnter ?? null]),
    [
      ["shamil-sections", "shamil-sections", "workspace", "open-attachment"],
      ["shamil-threads", "shamil-threads", "workspace", "show-threads"],
      ["shamil-plan", "shamil-plan-card", "chat", "show-plan-card"],
      ["shamil-board", "shamil-board", "workspace", "open-merged"],
      ["shamil-file-chip", "shamil-file-chip", "workspace", "focus-file-chip"],
      ["shamil-composer", "composer-add", "chat", "return-to-chat"],
    ],
  );
});

test("only step 5 waits for a click — and it ends when the popup is CLOSED, not opened", () => {
  SHAMIL_TOUR_STEPS.forEach((step, i) => {
    if (i === 4) return;
    assert.equal(step.advanceWhen, undefined, step.key);
    assert.equal(step.fallbackClick, undefined, step.key);
    assert.equal(step.fallbackWaits, undefined, step.key);
    assert.equal(step.hideWhile, undefined, step.key);
  });
  const chip = SHAMIL_TOUR_STEPS[4];
  // Press 19, read the section, close it → step 6. Advancing on the open
  // would let step 6 close the popup before it was read.
  assert.deepEqual(chip.advanceWhen, [{ kind: "dom", beat: "file-ref-dialog-dismissed" }]);
  // While the popup is open the tour paints nothing over it.
  assert.equal(chip.hideWhile, "file-ref-dialog-open");
});

test("step 5's stall «التالي» opens the popup and waits; it advances only if it could not click", () => {
  const chip = SHAMIL_TOUR_STEPS[4];
  assert.equal(chip.fallbackClick, "shamil-file-chip");
  assert.equal(chip.fallbackWaits, true);
  assert.equal(stallAdvances(chip, true), false);
  assert.equal(stallAdvances(chip, false), true);
});

test("the original script's stall «التالي» still clicks and advances", () => {
  for (const step of TOUR_STEPS) {
    assert.equal(step.fallbackWaits, undefined, step.key);
    assert.equal(step.hideWhile, undefined, step.key);
    assert.equal(stallAdvances(step, true), true, step.key);
    assert.equal(stallAdvances(step, false), true, step.key);
  }
  // Its click steps keep their old conditions.
  assert.deepEqual(TOUR_STEPS[0].advanceWhen, [{ kind: "store", beat: "wi-open" }]);
  assert.deepEqual(TOUR_STEPS[2].advanceWhen, [
    { kind: "store", beat: "reference-6" },
    { kind: "dom", beat: "source-dialog-open" },
  ]);
});

test("the tall blocks scroll to their top", () => {
  assert.deepEqual(
    SHAMIL_TOUR_STEPS.map((s) => s.scrollBlock ?? "center"),
    ["start", "start", "center", "start", "center", "center"],
  );
});

test("copy: exact acts, titles, cta and note", () => {
  assert.deepEqual(
    SHAMIL_TOUR_STEPS.map((s) => [s.act, s.title]),
    [
      ["المستند", "الأقسام"],
      ["المستند", "الخيوط"],
      ["البحث الشامل", "خطة البحث"],
      ["البحث الشامل", "تقرير واحد: نقاط القوة والضعف"],
      ["مستندك", "الربط بمستندك"],
      ["مستندك", "جرّب بمستندك"],
    ],
  );
  assert.equal(SHAMIL_TOUR_STEPS[4].cta, "جرّب اضغط 19.");
  assert.equal(SHAMIL_TOUR_STEPS[5].note, "متاح في باقات الاحترافية، والاحترافية بلس، والقصوى.");
  SHAMIL_TOUR_STEPS.forEach((step, i) => {
    if (i !== 4) assert.equal(step.cta, undefined, step.key);
    if (i !== 5) assert.equal(step.note, undefined, step.key);
  });
  assert.equal(TOUR_ARIA_LABEL.shamil, "جولة البحث الشامل");
});

test("copy: Latin digits only, and the fixture's numbers are where the spec put them", () => {
  for (const step of SHAMIL_TOUR_STEPS) {
    for (const text of [step.act, step.title, step.body, step.cta ?? "", step.note ?? ""]) {
      assert.ok(!ARABIC_INDIC.test(text), `${step.key}: ${text}`);
    }
  }
  for (const text of [...Object.values(TOUR_ARIA_LABEL), TOUR_UI.skip, TOUR_UI.next, TOUR_UI.finish]) {
    assert.ok(!ARABIC_INDIC.test(text), text);
  }
  assert.equal(TOUR_UI.progress(3, 6), "3 / 6");
  // DATA COUPLING (tour-content.ts header): 21 sections · 7 threads · 3 searches · section 19.
  assert.match(SHAMIL_TOUR_STEPS[0].body, /\b21 قسماً/);
  assert.match(SHAMIL_TOUR_STEPS[1].body, /\b7 خيوط/);
  assert.match(SHAMIL_TOUR_STEPS[2].body, /\b3 أبحاث/);
  assert.equal(SHAMIL_FILE_CHIP_SECTION, 19);
});
