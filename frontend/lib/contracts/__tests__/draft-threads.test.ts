import assert from "node:assert/strict";
import { test } from "node:test";

import {
  DRAFT_COPY,
  basedOnDraftNo,
  draftPosition,
  groupDraftThreads,
  isThreadDraft,
  writerProgressLine,
  type DraftItemLike,
} from "../draft-threads";

let clock = 0;
function draft(id: string, thread: string | null, no: number | null, basedOn: string | null = null): DraftItemLike {
  clock += 1;
  return {
    item_id: id,
    kind: "agent_writing",
    title: thread ?? id,
    created_at: new Date(Date.UTC(2026, 11, 1, 0, clock)).toISOString(),
    ...(thread ? { draft_thread_id: thread, draft_no: no, based_on_item_id: basedOn } : {}),
  };
}

test("an item without the thread fields is an ordinary card (feature off)", () => {
  const off = draft("a", null, null);
  assert.equal(isThreadDraft(off), false);
  assert.deepEqual(groupDraftThreads([off]), []);
  assert.equal(draftPosition(off, [off]), null);
  assert.equal(isThreadDraft(null), false);
});

test("one card per document, the one updated last on top, drafts in order", () => {
  const memo1 = draft("m1", "memo", 1);
  const letter1 = draft("l1", "letter", 1);
  const memo2 = draft("m2", "memo", 2, "m1");
  const threads = groupDraftThreads([memo2, letter1, memo1]);
  assert.deepEqual(threads.map((t) => t.thread_id), ["memo", "letter"]);
  assert.deepEqual(threads[0].drafts.map((d) => d.item_id), ["m1", "m2"]);
  assert.equal(threads[0].latest.item_id, "m2");
  assert.equal(threads[0].base, null);
});

test("a draft built on an earlier one, not on the one before it", () => {
  const items = [draft("m1", "memo", 1), draft("m2", "memo", 2, "m1"), draft("m3", "memo", 3, "m1")];
  const at = draftPosition(items[2], items)!;
  assert.equal(basedOnDraftNo(at.thread.latest, at.thread), 1);
  assert.equal(at.no, 3);
  assert.equal(at.of, 3);
  assert.equal(at.isLatest, true);
  assert.equal(at.previous?.item_id, "m2");
  assert.equal(at.next, null);
  const first = draftPosition(items[0], items)!;
  assert.equal(first.isLatest, false);
  assert.equal(first.previous, null);
  assert.equal(first.next?.item_id, "m2");
});

test("a new thread links the draft of the other document it was built on", () => {
  const items = [draft("m1", "memo", 1), draft("x1", "long", 1, "m1")];
  const [long, memo] = groupDraftThreads(items);
  assert.equal(long.base?.item_id, "m1");
  assert.equal(basedOnDraftNo(long.latest, long), null);
  assert.equal(memo.base, null);
  // The base was deleted: no link.
  assert.equal(groupDraftThreads([items[1]])[0].base, null);
});

test("a deleted draft leaves the numbers of the others alone", () => {
  const items = [draft("m1", "memo", 1), draft("m3", "memo", 3)];
  const at = draftPosition(items[1], items)!;
  assert.equal(DRAFT_COPY.noOf(at.no, at.of), "المسودة 3 من 3");
  assert.equal(at.previous?.item_id, "m1");
  const alone = draftPosition(items[1], [items[1]])!;
  assert.equal(DRAFT_COPY.noOf(alone.no, alone.of), "المسودة 3");
});

test("an open draft newer than the list still has its place", () => {
  const m1 = draft("m1", "memo", 1);
  const m2 = draft("m2", "memo", 2, "m1");
  const at = draftPosition(m2, [m1])!;
  assert.equal(at.of, 2);
  assert.equal(at.previous?.item_id, "m1");
});

test("the copy: Arabic counts, Latin digits", () => {
  assert.equal(DRAFT_COPY.earlierCount(1), "مسودة سابقة واحدة");
  assert.equal(DRAFT_COPY.earlierCount(2), "مسودتان سابقتان");
  assert.equal(DRAFT_COPY.earlierCount(5), "5 مسودات سابقة");
  assert.equal(DRAFT_COPY.earlierCount(11), "11 مسودة سابقة");
});

test("the composer's line follows what the writer does", () => {
  assert.equal(writerProgressLine(null, true), null);
  assert.equal(writerProgressLine({ phase: "planning" }, false), "يُعدّ الكاتب خطة المستند…");
  // Over an open draft the planner is only reading it.
  assert.equal(writerProgressLine({ phase: "planning" }, true), null);
  assert.equal(writerProgressLine({ phase: "summarizing", draft_no: 2 }, true), "الكاتب يكتب المسودة 2…");
  assert.equal(writerProgressLine({ phase: "writing" }, true), "الكاتب يكتب مستنداً جديداً…");
  assert.equal(writerProgressLine({ phase: "writing" }, false), "الكاتب يكتب المستند…");
  assert.equal(writerProgressLine({ phase: "someday" }, true), null);
});
