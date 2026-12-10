import assert from "node:assert/strict";
import { test } from "node:test";

import {
  CHAT_SHARE_FOR_SEARCH,
  CHAT_SHARE_FOR_WRITER,
  chatShareForOpenedItem,
} from "../workspace-split";

test("legal analysis and «بحث شامل» open with the chat at 40% (pane 60%)", () => {
  assert.equal(CHAT_SHARE_FOR_SEARCH, 40);
  assert.equal(chatShareForOpenedItem("agent_search", "legal_synthesis"), 40);
  assert.equal(chatShareForOpenedItem("agent_search", "extended_synthesis"), 40);
});

test("writer output opens with the chat at 25%", () => {
  assert.equal(CHAT_SHARE_FOR_WRITER, 25);
  assert.equal(chatShareForOpenedItem("agent_writing", undefined), 25);
  assert.equal(chatShareForOpenedItem("agent_writing", "memo"), 25);
});

test("everything else keeps the user's split", () => {
  assert.equal(chatShareForOpenedItem("agent_search", undefined), null);
  assert.equal(chatShareForOpenedItem("note", null), null);
  assert.equal(chatShareForOpenedItem("attachment", null), null);
  assert.equal(chatShareForOpenedItem("pinned_texts", "pinned_texts"), null);
  assert.equal(chatShareForOpenedItem(undefined, undefined), null);
});
