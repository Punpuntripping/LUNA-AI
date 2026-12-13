import assert from "node:assert/strict";
import { test } from "node:test";

import {
  definiteWorkspaceName,
  sourceKindLabel,
  workspaceCardLabel,
} from "../workspace-labels";

/**
 * A card's names in-app: its pill in «المخرجات», the «افتح ال…» button and the
 * kind label on the «افتح المصادر» rows (.claude/plans/sources_button_outputs.md §2).
 *
 * Run:  cd frontend && npx tsx --test lib/__tests__/workspace-labels.test.ts
 */

test("a deep search report is «بحث عميق» in-app (subtype legal_synthesis unchanged)", () => {
  assert.equal(workspaceCardLabel("agent_search", "legal_synthesis"), "بحث عميق");
  assert.equal(definiteWorkspaceName({ kind: "agent_search", subtype: "legal_synthesis" }), "البحث العميق");
  assert.equal(sourceKindLabel("agent_search", "legal_synthesis"), "بحث عميق");
});

test("«بحث شامل», quick search and drafts", () => {
  assert.equal(workspaceCardLabel("agent_search", "extended_synthesis"), "بحث شامل");
  assert.equal(definiteWorkspaceName({ kind: "agent_search", subtype: "extended_synthesis" }), "البحث الشامل");
  assert.equal(sourceKindLabel("agent_search", "extended_synthesis"), "بحث شامل");

  // Quick search: no subtype.
  assert.equal(definiteWorkspaceName({ kind: "agent_search", subtype: null }), "نتيجة البحث");
  assert.equal(sourceKindLabel("agent_search", null), "نتيجة البحث");
  assert.equal(sourceKindLabel("agent_search", "something_new"), "نتيجة البحث");

  // Every draft is «مسودة» on the menu row, whatever its template.
  assert.equal(sourceKindLabel("agent_writing", "defense_brief"), "مسودة");
  assert.equal(sourceKindLabel("agent_writing", "memo"), "مسودة");
  assert.equal(sourceKindLabel("agent_writing", undefined), "مسودة");
});

test("a reply with no output keeps its other cards, named as their pill (Q1)", () => {
  assert.equal(sourceKindLabel("note", "memo"), "مذكرة");
  assert.equal(sourceKindLabel("note", null), "ملاحظة");
  assert.equal(sourceKindLabel("pinned_texts", "pinned_texts"), "نصوص مثبّتة");
  assert.equal(sourceKindLabel("attachment", undefined), "مرفق");
});

test("the card pill keeps its old rules (raw subtype shown, kind as fallback)", () => {
  assert.equal(workspaceCardLabel("note", "memo"), "مذكرة");
  assert.equal(workspaceCardLabel("agent_writing", "defense_brief"), "defense_brief");
  assert.equal(workspaceCardLabel("agent_search", undefined), "بحث");
  assert.equal(workspaceCardLabel("pinned_texts", "pinned_texts"), "نصوص مثبّتة");
});

test("«افتح المصدر» while the card is not known", () => {
  assert.equal(definiteWorkspaceName(undefined), "المصدر");
  assert.equal(definiteWorkspaceName({ kind: "agent_writing" }), "المسودة");
  assert.equal(definiteWorkspaceName({ kind: "note", subtype: "memo" }), "المذكرة");
});
