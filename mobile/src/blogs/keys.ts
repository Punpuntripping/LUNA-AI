// TanStack Query keys of مدوناتي — the web's `myBlogsKeys`
// (frontend/hooks/use-my-blogs.ts) plus the public snapshot read of
// `/blogs/[token]`. `lists()` is the prefix over the unfiltered list and every
// search; `list()` (no term) is the only entry a `setQueryData` patch rewrites.
// Shared with the composer's «مدونة» sheet (composer-extras/keys.ts).

export const myBlogsKeys = {
  all: ["my-blogs"] as const,
  lists: () => [...myBlogsKeys.all, "list"] as const,
  list: (q = "") => [...myBlogsKeys.lists(), q] as const,
};

/** `GET /public/blog/{token}` (web `["public-blog", token]`). */
export const publicBlogKeys = {
  post: (token: string) => ["public-blog", token] as const,
};
