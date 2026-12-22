// «المسودات» as threads (.claude/plans/writer_lead_drafts.md §3.6, §3.7): every
// edit or summary of a document is the next draft of its thread; a rewrite or an
// expansion starts a new thread, «مبنية على» the draft it came from.
//
// The backend sends `draft_thread_id` / `draft_no` / `based_on_item_id` /
// `change_label` on an `agent_writing` item only while the feature is on for the
// user; without them an item is an ordinary card, as before.
//
// Pure TypeScript — shared by web (`@/lib/contracts`) and mobile (`@contracts`).

import type { WorkspaceItem } from "./agents";

/** What the grouping reads of an item. */
export type DraftItemLike = Pick<
  WorkspaceItem,
  | "item_id"
  | "kind"
  | "title"
  | "created_at"
  | "draft_thread_id"
  | "draft_no"
  | "based_on_item_id"
  | "change_label"
>;

export interface DraftThread<T extends DraftItemLike = WorkspaceItem> {
  thread_id: string;
  /** Oldest first. Never empty. */
  drafts: T[];
  latest: T;
  /** The draft of ANOTHER thread this one was built on, while it still exists. */
  base: T | null;
}

/** Where one draft stands in its thread. */
export interface DraftPosition<T extends DraftItemLike = WorkspaceItem> {
  thread: DraftThread<T>;
  no: number;
  /** The newest draft's number; null when the thread shows a single draft. */
  of: number | null;
  isLatest: boolean;
  previous: T | null;
  next: T | null;
}

/** The item is a draft of a thread (the feature is on for its owner). */
export function isThreadDraft(
  item: { kind: string; draft_thread_id?: string | null; draft_no?: number | null } | null | undefined,
): boolean {
  return (
    !!item &&
    item.kind === "agent_writing" &&
    typeof item.draft_thread_id === "string" &&
    typeof item.draft_no === "number"
  );
}

/** The drafts among `items` as threads, the one updated last first. */
export function groupDraftThreads<T extends DraftItemLike>(items: readonly T[]): DraftThread<T>[] {
  const byThread = new Map<string, T[]>();
  const byId = new Map<string, T>();
  for (const item of items) {
    if (!isThreadDraft(item)) continue;
    byId.set(item.item_id, item);
    const id = item.draft_thread_id as string;
    const drafts = byThread.get(id);
    if (drafts) drafts.push(item);
    else byThread.set(id, [item]);
  }
  const threads: DraftThread<T>[] = [];
  byThread.forEach((drafts, thread_id) => {
    drafts.sort((a, b) => (a.draft_no as number) - (b.draft_no as number));
    let base: T | null = null;
    for (const d of drafts) {
      const from = d.based_on_item_id ? byId.get(d.based_on_item_id) : undefined;
      if (from && from.draft_thread_id !== thread_id) {
        base = from;
        break;
      }
    }
    threads.push({ thread_id, drafts, latest: drafts[drafts.length - 1], base });
  });
  return threads.sort((a, b) => Date.parse(b.latest.created_at) - Date.parse(a.latest.created_at));
}

/** `item`'s place among the conversation's items; null when it is not a draft. */
export function draftPosition<T extends DraftItemLike>(
  item: T | null | undefined,
  items: readonly T[],
): DraftPosition<T> | null {
  if (!item || !isThreadDraft(item)) return null;
  // The open item can be newer than the list (its refetch is still on the way).
  const all = items.some((i) => i.item_id === item.item_id) ? items : [...items, item];
  const thread = groupDraftThreads(all).find((t) => t.thread_id === item.draft_thread_id);
  if (!thread) return null;
  const at = thread.drafts.findIndex((d) => d.item_id === item.item_id);
  return {
    thread,
    no: item.draft_no as number,
    of: thread.drafts.length > 1 ? (thread.latest.draft_no as number) : null,
    isLatest: at === thread.drafts.length - 1,
    previous: thread.drafts[at - 1] ?? null,
    next: thread.drafts[at + 1] ?? null,
  };
}

/** The number of the draft of the SAME thread this one was built on. */
export function basedOnDraftNo<T extends DraftItemLike>(draft: T, thread: DraftThread<T>): number | null {
  if (!draft.based_on_item_id) return null;
  return thread.drafts.find((d) => d.item_id === draft.based_on_item_id)?.draft_no ?? null;
}

/** `event: writer_progress` — what the writer is doing now (the composer's line). */
export interface SSEWriterProgress {
  phase: "planning" | "editing" | "summarizing" | "writing" | (string & {});
  /** The number of the draft being written (editing / summarizing). */
  draft_no?: number;
}

export const DRAFT_COPY = {
  latest: "الأحدث",
  earlier: "مسودة سابقة",
  basedOn: "مبنية على:",
  back: "ارجع للمسودة السابقة",
  forward: "المسودة التالية",
  hideEarlier: "إخفاء المسودات السابقة",
  earlierNotice: "أنت تقرأ مسودة سابقة. أي تعديل تطلبه الآن يُبنى عليها، ويُضاف كمسودة جديدة.",
  target: "طلبك على:",
  placeholder: "اطلب تعديلاً أو تلخيصاً أو توسيع قسم",
  no: (n: number) => `المسودة ${n}`,
  noOf: (n: number, of: number | null) => (of === null ? `المسودة ${n}` : `المسودة ${n} من ${of}`),
  basedOnDraft: (n: number) => `مبنية على المسودة ${n}`,
  /** The link to the draft of another document. */
  reference: (title: string, n: number) => `${title}، المسودة ${n}`,
  /** «مسودتان سابقتان» — the drafts behind the card. */
  earlierCount: (n: number) =>
    n === 1
      ? "مسودة سابقة واحدة"
      : n === 2
        ? "مسودتان سابقتان"
        : `${n} ${n > 10 ? "مسودة" : "مسودات"} سابقة`,
} as const;

/**
 * The composer's line while the writer works; null when there is nothing to say
 * yet. `draftOpen`: a request made over an open draft is about that draft, so
 * «planning» says nothing (the writer is still reading it) and a new thread is
 * «مستنداً جديداً».
 */
export function writerProgressLine(
  progress: SSEWriterProgress | null | undefined,
  draftOpen: boolean,
): string | null {
  if (!progress) return null;
  switch (progress.phase) {
    case "planning":
      return draftOpen ? null : "يُعدّ الكاتب خطة المستند…";
    case "editing":
    case "summarizing":
      return progress.draft_no ? `الكاتب يكتب المسودة ${progress.draft_no}…` : "الكاتب يكتب المستند…";
    case "writing":
      return draftOpen ? "الكاتب يكتب مستنداً جديداً…" : "الكاتب يكتب المستند…";
    default:
      return null;
  }
}
