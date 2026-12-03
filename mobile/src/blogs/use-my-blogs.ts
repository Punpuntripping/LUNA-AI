import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import type { MyBlogsResponse } from "@contracts";

import { getPublicBlogPost, importBlog, listMyBlogs, unpublishPost } from "@/api/blog-items";

import { withoutPost } from "./blogs-model";
import { myBlogsKeys, publicBlogKeys } from "./keys";

export { myBlogsKeys, publicBlogKeys } from "./keys";

// مدوناتي server state — port of the web's hooks/use-my-blogs.ts plus the
// calls of ImportBlogDialog and /blogs/[token].

/** مدوناتي; `q` (already past the 3-character floor) ranks it by BM25. */
export function useMyBlogs(q = "") {
  const term = q.trim();
  return useQuery({
    queryKey: myBlogsKeys.list(term),
    queryFn: () => listMyBlogs(term),
    placeholderData: keepPreviousData,
  });
}

/** The snapshot behind a token (web `["public-blog", token]`). */
export function usePublicBlogPost(token: string | undefined) {
  return useQuery({
    queryKey: publicBlogKeys.post(token ?? ""),
    queryFn: () => getPublicBlogPost(token ?? ""),
    enabled: !!token,
    // A revoked / unknown token is a 404 — no point asking again.
    retry: false,
  });
}

/** «إضافة برابط» — every مدوناتي list refetches after it. */
export function useImportBlog() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (tokenOrUrl: string) => importBlog(tokenOrUrl),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: myBlogsKeys.all });
    },
  });
}

/** «حذف» — the post leaves the unfiltered list at once; every list refetches. */
export function useUnpublishPost() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (postId: string) => unpublishPost(postId),
    onSuccess: (_data, postId) => {
      qc.setQueryData<MyBlogsResponse>(myBlogsKeys.list(), (prev) => withoutPost(prev, postId));
      void qc.invalidateQueries({ queryKey: myBlogsKeys.lists() });
    },
  });
}
