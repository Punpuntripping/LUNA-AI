import assert from "node:assert/strict";
import { test } from "node:test";

import { tourAttachmentItemId, tourMergedItemId } from "../tour-targets";
import type { WorkspaceItem } from "../../../lib/contracts/agents";

/**
 * The «البحث الشامل» tour finds its items in the workspace list — never by a
 * hardcoded id (shamil_demo_tour.md, Web §4).
 *
 * Run:  cd frontend && npx tsx --test components/tour/__tests__/*.test.ts
 */

type Row = Pick<WorkspaceItem, "item_id" | "kind" | "metadata">;

const row = (item_id: string, kind: WorkspaceItem["kind"], metadata: Record<string, unknown> = {}): Row => ({
  item_id,
  kind,
  metadata,
});

// The fixture's shape: WI-1 attachment, WI-2 pins, WI-3/4/5 reports, WI-6 merged.
const FIXTURE: Row[] = [
  row("wi-6", "agent_search", { subtype: "extended_synthesis" }),
  row("wi-5", "agent_search", { subtype: "legal_synthesis" }),
  row("wi-4", "agent_search", { subtype: "legal_synthesis" }),
  row("wi-3", "agent_search", { subtype: "legal_synthesis" }),
  row("wi-2", "pinned_texts"),
  row("wi-1", "attachment"),
];

test("the attachment is the kind-`attachment` row", () => {
  assert.equal(tourAttachmentItemId(FIXTURE), "wi-1");
});

test("the merged item is the `extended_synthesis` agent_search row", () => {
  assert.equal(tourMergedItemId(FIXTURE), "wi-6");
});

test("order does not matter; the first match wins", () => {
  const reversed = [...FIXTURE].reverse();
  assert.equal(tourAttachmentItemId(reversed), "wi-1");
  assert.equal(tourMergedItemId(reversed), "wi-6");
  assert.equal(
    tourAttachmentItemId([row("a", "attachment"), row("b", "attachment")]),
    "a",
  );
});

test("the subtype on another kind is not the merged item", () => {
  assert.equal(tourMergedItemId([row("n", "note", { subtype: "extended_synthesis" })]), null);
});

test("nothing to find → null (the step waits; the card says the anchor is missing)", () => {
  assert.equal(tourAttachmentItemId(undefined), null);
  assert.equal(tourMergedItemId(null), null);
  assert.equal(tourAttachmentItemId([]), null);
  assert.equal(tourMergedItemId([row("x", "agent_search", { subtype: "legal_synthesis" })]), null);
});
