import { useCallback, useState } from "react";

import { SEARCH_DEBOUNCE_MS, SEARCH_MIN_LENGTH, searchTerm } from "./search-model";
import { useDebouncedValue } from "./use-debounced-value";

export interface SearchQueryState {
  /** Raw input — bind to the box. */
  value: string;
  setValue: (next: string) => void;
  /** Debounced, trimmed, "" below the 3-character floor — what to send. */
  query: string;
  /** A search is narrowing the list (`query` is non-empty). */
  isSearching: boolean;
  reset: () => void;
}

/** Port of the web's `useSearchQuery` (frontend/hooks/use-search.ts). */
export function useSearchQuery(minLength: number = SEARCH_MIN_LENGTH): SearchQueryState {
  const [value, setValue] = useState("");
  const debounced = useDebouncedValue(value, SEARCH_DEBOUNCE_MS);
  const query = searchTerm(debounced, minLength);
  const reset = useCallback(() => setValue(""), []);
  return { value, setValue, query, isSearching: query.length > 0, reset };
}
