// TanStack Query keys of قوالبي — the web's `templateKeys`
// (frontend/hooks/use-templates.ts). `lists()` is the invalidation prefix over
// the unfiltered list AND every live search; `list()` (no term) is the one
// entry a `setQueryData` splice may touch (a BM25 ranking is the server's).
// Shared with the composer's «قالب» picker (composer-extras/keys.ts).

export const templateKeys = {
  all: ["templates"] as const,
  lists: () => [...templateKeys.all, "list"] as const,
  list: (q = "") => [...templateKeys.lists(), q] as const,
  detail: (id: string) => [...templateKeys.all, "detail", id] as const,
};
