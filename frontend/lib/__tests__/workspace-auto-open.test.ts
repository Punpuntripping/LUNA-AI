import assert from "node:assert/strict";
import { test } from "node:test";

import {
  RUN_AUTO_OPEN_START,
  cardToOpenAtDone,
  onCardCreated,
  type CreatedCard,
  type RunAutoOpen,
} from "../workspace-auto-open";

/**
 * Which new cards open the pane during a run (.claude/plans/sources_button_outputs.md §3).
 *
 * Run:  cd frontend && npx tsx --test lib/__tests__/workspace-auto-open.test.ts
 */

const report = (id: string): CreatedCard => ({ item_id: id, kind: "agent_search", subtype: "legal_synthesis" });
const merged: CreatedCard = { item_id: "merged", kind: "agent_search", subtype: "extended_synthesis" };
const pins: CreatedCard = { item_id: "pins", kind: "pinned_texts", subtype: "pinned_texts" };

/** Feed a run's cards in order; the cards that opened, and the state left for `done`. */
function run(cards: CreatedCard[], inShamilRun: boolean): { opened: string[]; state: RunAutoOpen } {
  let state = RUN_AUTO_OPEN_START;
  const opened: string[] = [];
  for (const card of cards) {
    const d = onCardCreated(state, card, inShamilRun);
    state = d.state;
    if (d.open) opened.push(card.item_id);
  }
  return { opened, state };
}

test("«بحث شامل»: reports never open; the merged answer does; nothing more at done", () => {
  const { opened, state } = run([pins, report("r1"), report("r2"), merged], true);
  assert.deepEqual(opened, ["merged"]);
  assert.equal(cardToOpenAtDone(state), null);
});

test("«بحث شامل» with no merged answer: its FIRST report opens at done (Q3)", () => {
  const { opened, state } = run([report("r1"), pins, report("r2"), report("r3")], true);
  assert.deepEqual(opened, []);
  assert.deepEqual(cardToOpenAtDone(state), report("r1"));
});

test("«بحث شامل» that filed nothing opens nothing at done", () => {
  const { opened, state } = run([pins], true);
  assert.deepEqual(opened, []);
  assert.equal(cardToOpenAtDone(state), null);
});

test("an ordinary deep search and the writer open as before; pins never", () => {
  const deep = run([pins, report("r1")], false);
  assert.deepEqual(deep.opened, ["r1"]);
  assert.equal(cardToOpenAtDone(deep.state), null);

  const draft: CreatedCard = { item_id: "d1", kind: "agent_writing", subtype: "defense_brief" };
  const writer = run([draft], false);
  assert.deepEqual(writer.opened, ["d1"]);
  assert.equal(cardToOpenAtDone(writer.state), null);
});

test("the start state is never mutated", () => {
  run([report("r1"), merged], true);
  assert.deepEqual(RUN_AUTO_OPEN_START, { firstShamilReport: null, mergedAnswer: false });
});
