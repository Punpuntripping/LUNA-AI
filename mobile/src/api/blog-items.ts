import type {
  BlogItemRequest,
  BlogItemResponse,
  BlogPostPublic,
  ImportBlogResponse,
  MyBlogsResponse,
} from "@contracts";

import { apiFetch } from "./client";

// «مدونة» in the composer and مدوناتي — backend/app/api/blog.py (web
// `api.createBlogItem`, `api.listMyBlogs`, `api.importBlog`, `api.unpublishPost`,
// `workspaceApi.delete`, and the `/blogs/[token]` page's public read).

/** Same floor as the server's `normalize_query` (a shorter `q` is a 400). */
const BLOG_SEARCH_MIN_CHARS = 3;

/** Copy a published post (share URL or bare token) into the conversation as a
 *  `kind='agent_search'` workspace item; server-deduped per conversation. */
export function createBlogItem(conversationId: string, tokenOrUrl: string): Promise<BlogItemResponse> {
  const body: BlogItemRequest = { token: tokenOrUrl };
  return apiFetch<BlogItemResponse>(`/conversations/${encodeURIComponent(conversationId)}/blog-items`, {
    method: "POST",
    body,
  });
}

/** مدوناتي — the caller's own posts, newest first; with a term of 3+
 *  characters, BM25-ranked over title + body. A shorter term is dropped. */
export function listMyBlogs(q = ""): Promise<MyBlogsResponse> {
  const term = q.trim();
  const suffix = term.length >= BLOG_SEARCH_MIN_CHARS ? `?q=${encodeURIComponent(term)}` : "";
  return apiFetch<MyBlogsResponse>(`/blogs/mine${suffix}`);
}

/** «إضافة برابط» — snapshot-copy a shared post into مدوناتي (idempotent per
 *  root post: `already_saved`). */
export function importBlog(tokenOrUrl: string): Promise<ImportBlogResponse> {
  const body: BlogItemRequest = { token: tokenOrUrl };
  return apiFetch<ImportBlogResponse>("/blogs/import", { method: "POST", body });
}

/** «حذف» on a post of مدوناتي — owner-only revoke; the public link stops working. */
export function unpublishPost(postId: string): Promise<{ success: boolean }> {
  return apiFetch<{ success: boolean }>(`/blog/posts/${encodeURIComponent(postId)}`, { method: "DELETE" });
}

/** The snapshot behind a share token (a public route — no session needed). */
export function getPublicBlogPost(token: string): Promise<BlogPostPublic> {
  return apiFetch<BlogPostPublic>(`/public/blog/${encodeURIComponent(token)}`, { auth: false });
}

/** Removing a blog chip deletes the item ONLY when that chip's import created
 *  it (never a server-dedup reuse) — same rule as the web. */
export function deleteBlogChipItem(itemId: string): Promise<{ success: boolean }> {
  return apiFetch<{ success: boolean }>(`/workspace/${encodeURIComponent(itemId)}`, { method: "DELETE" });
}
