// The private-collection search box rules (web `useSearchQuery` +
// `SearchBar`, frontend/hooks/use-search.ts, frontend/lib/search/copy.ts) —
// pure, unit-tested. قوالبي and مدوناتي both use them.

/** The server's BM25 floor: a shorter term is a 400, so it is never sent. */
export const SEARCH_MIN_LENGTH = 3;
/** Quiet time before a keystroke becomes a request (web SEARCH_DEBOUNCE_MS). */
export const SEARCH_DEBOUNCE_MS = 250;

/** COPIED from the web's SEARCH_COPY (frontend/lib/search/copy.ts). */
export const SEARCH_COPY = {
  minLengthHint: "اكتب 3 أحرف على الأقل للبحث",
  clear: "مسح البحث",
  emptyTitle: "لا توجد نتائج",
  emptyHint: "جرّب كلمات بحث أخرى",
} as const;

/** The term to SEND: trimmed, and "" until it clears the floor. */
export function searchTerm(debounced: string, minLength: number = SEARCH_MIN_LENGTH): string {
  const t = debounced.trim();
  return t.length >= minLength ? t : "";
}

/** «اكتب 3 أحرف…» shows under a 1–2 character value (web SearchBar). */
export function showMinLengthHint(value: string, minLength: number = SEARCH_MIN_LENGTH): boolean {
  const n = value.trim().length;
  return n > 0 && n < minLength;
}

/**
 * The box appears once the collection has shown something, then STAYS (web
 * MyBlogsGrid / MyTemplatesGrid latch): during a search the list is the
 * FILTERED set, so deriving it from the length would hide the box on a
 * no-match query. A user with nothing at all never sees a box.
 */
export function nextEverHadItems(everHad: boolean, visibleCount: number): boolean {
  return everHad || visibleCount > 0;
}

export function showSearchBox(everHad: boolean, isSearching: boolean): boolean {
  return everHad || isSearching;
}

export type CollectionView = "loading" | "error" | "search-empty" | "empty" | "list";

/** Which state the grid shows, in the web's order: spinner → error →
 *  «لا توجد نتائج» (a search matched nothing) → the empty state → cards. */
export function collectionView(s: { isLoading: boolean; isError: boolean; count: number; isSearching: boolean }): CollectionView {
  if (s.isLoading) return "loading";
  if (s.isError) return "error";
  if (s.count === 0) return s.isSearching ? "search-empty" : "empty";
  return "list";
}
