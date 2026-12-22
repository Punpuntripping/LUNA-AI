// Hand edits still inside the autosave delay. A message about the open draft is
// built on what the server holds, so the send saves them first
// (.claude/plans/writer_lead_drafts.md §3.7).

/** Saves what is unsaved now. Resolves to false when that failed. */
type Flush = () => Promise<boolean>;

const editors = new Map<string, Flush>();

/** How long a send waits for the save before it gives up. */
const FLUSH_TIMEOUT_MS = 15_000;

/** An editor showing `docId` registers its flush; returns the unregister. */
export function registerPendingEdits(docId: string, flush: Flush): () => void {
  editors.set(docId, flush);
  return () => {
    if (editors.get(docId) === flush) editors.delete(docId);
  };
}

/** True when nothing of `docId` is left unsaved (also when no editor shows it). */
export async function flushPendingEdits(docId: string): Promise<boolean> {
  const flush = editors.get(docId);
  if (!flush) return true;
  let timer: ReturnType<typeof setTimeout> | undefined;
  const late = new Promise<boolean>((resolve) => {
    timer = setTimeout(() => resolve(false), FLUSH_TIMEOUT_MS);
  });
  try {
    return await Promise.race([flush(), late]);
  } catch {
    return false;
  } finally {
    clearTimeout(timer);
  }
}
