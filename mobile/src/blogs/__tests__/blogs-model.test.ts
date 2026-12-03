/// <reference types="node" />
import assert from "node:assert/strict";
import { describe, test } from "node:test";

import type { BlogPostPublic, MyBlogItem, MyBlogsResponse, Reference } from "@contracts";

import {
  blogByline,
  blogCardTitle,
  blogKindLabel,
  blogReading,
  blogSubtypeLabel,
  findMyPost,
  importResultLine,
  publicBlogUrl,
  validateImportLink,
  withoutPost,
} from "../blogs-model";
import { blogHref, blogsHref } from "../hrefs";
import { myBlogsKeys, publicBlogKeys } from "../keys";

// مدوناتي — ports of frontend/components/blogs/MyBlogsGrid.tsx,
// ImportBlogDialog.tsx, frontend/app/blogs/[token]/page.tsx and the reading
// rules of frontend/components/blog/PublicAnswerView.tsx + BlogArticleView.tsx.

function item(over: Partial<MyBlogItem> = {}): MyBlogItem {
  return {
    post_id: "p1",
    token: "a".repeat(32),
    title: "عنوان",
    snippet: "مقتطف",
    subtype: null,
    display_mode: "title",
    is_public: false,
    is_imported: false,
    created_at: "2026-11-30T10:00:00Z",
    ...over,
  };
}

function post(over: Partial<BlogPostPublic> = {}): BlogPostPublic {
  return {
    question_text: "",
    title: null,
    content_md: "",
    references: [],
    subtype: null,
    created_at: "2026-11-30T10:00:00Z",
    display_mode: "question",
    ...over,
  };
}

function ref(n: number, title: string): Reference {
  return { n, ref_id: `r${n}`, domain: "regulations", title, snippet: "", relevance: "high" } as unknown as Reference;
}

describe("cards", () => {
  test("kind chip: «مدونة» (title mode) / «سؤال» (question mode)", () => {
    assert.equal(blogKindLabel("title"), "مدونة");
    assert.equal(blogKindLabel("question"), "سؤال");
  });

  test("blank title → «بدون عنوان»", () => {
    assert.equal(blogCardTitle(null), "بدون عنوان");
    assert.equal(blogCardTitle("  "), "بدون عنوان");
    assert.equal(blogCardTitle(" ع "), "ع");
  });
});

describe("management view", () => {
  test("public URL = web origin + /blog/<token>", () => {
    assert.equal(publicBlogUrl("https://rayhanai.com", "abc"), "https://rayhanai.com/blog/abc");
    assert.equal(publicBlogUrl("https://rayhanai.com/", "abc"), "https://rayhanai.com/blog/abc");
  });

  test("findMyPost: «حذف» only for a token that is mine", () => {
    const list: MyBlogsResponse = { posts: [item({ token: "t1", post_id: "p1" }), item({ token: "t2", post_id: "p2" })] };
    assert.equal(findMyPost(list, "t2")?.post_id, "p2");
    assert.equal(findMyPost(list, "t3"), undefined);
    assert.equal(findMyPost(undefined, "t1"), undefined);
  });

  test("withoutPost drops the deleted post", () => {
    const list: MyBlogsResponse = { posts: [item({ post_id: "p1" }), item({ post_id: "p2" })] };
    assert.deepEqual(
      withoutPost(list, "p1")?.posts.map((p) => p.post_id),
      ["p2"],
    );
    assert.equal(withoutPost(undefined, "p1"), undefined);
  });
});

describe("import sheet", () => {
  test("blank → «الصق رابط المدونة.»; anything else goes to the server trimmed", () => {
    assert.deepEqual(validateImportLink("  "), { ok: false, error: "الصق رابط المدونة." });
    assert.deepEqual(validateImportLink(" https://rayhanai.com/blog/x "), { ok: true, link: "https://rayhanai.com/blog/x" });
  });

  test("result line", () => {
    assert.equal(importResultLine(true), "هذه المدونة موجودة لديك مسبقًا");
    assert.equal(importResultLine(false), "تمت الإضافة إلى مدوناتك");
  });
});

describe("blogReading — question mode (web PublicAnswerView)", () => {
  test("a real question: the «السؤال» card, no duplicate heading", () => {
    const r = blogReading(post({ question_text: "ما حكم؟", subtype: "legal_synthesis" }));
    assert.equal(r.question, "ما حكم؟");
    assert.equal(r.heading, null);
    assert.equal(r.hero, false);
    assert.equal(r.subtypeLabel, "تحليل قانوني");
    assert.equal(r.copyLabel, "نسخ");
    assert.equal(r.showByline, false);
  });

  test("a question AND a distinct title: both", () => {
    const r = blogReading(post({ question_text: "ما حكم؟", title: "العنوان" }));
    assert.equal(r.question, "ما حكم؟");
    assert.equal(r.heading, "العنوان");
    assert.equal(r.hero, false);
  });

  test("no question: the title becomes the hero", () => {
    const r = blogReading(post({ title: "العنوان" }));
    assert.equal(r.question, null);
    assert.equal(r.heading, "العنوان");
    assert.equal(r.hero, true);
  });

  test("nothing to show → no heading", () => {
    assert.equal(blogReading(post()).heading, null);
  });

  test("copy: body + «المراجع» lines in n order; file-ref tags dropped", () => {
    const r = blogReading(post({ content_md: "نص [F1·S7] تم", references: [ref(2, "ب"), ref(1, "أ")] }));
    assert.ok(!r.body.includes("[F1·S7]"));
    assert.ok(r.copyText.startsWith(r.body));
    assert.ok(r.copyText.includes("\n\nالمراجع\n1-"));
    assert.ok(r.copyText.indexOf("1-") < r.copyText.indexOf("2-"));
  });
});

describe("blogReading — title mode (web BlogArticleView)", () => {
  test("always the hero with the byline; title else the question", () => {
    const r = blogReading(post({ display_mode: "title", title: " مقال ", subtype: "memo" }));
    assert.equal(r.mode, "title");
    assert.equal(r.heading, "مقال");
    assert.equal(r.hero, true);
    assert.equal(r.showByline, true);
    assert.equal(r.subtypeLabel, "مذكرة");
    assert.equal(r.copyLabel, "نسخ المقال");
    assert.equal(blogReading(post({ display_mode: "title", question_text: "س" })).heading, "س");
  });

  test("the copy drops the inline marketing images", () => {
    const r = blogReading(post({ display_mode: "title", content_md: "قبل\n\n![بطاقة](https://x/blog-cards/a.png)\n\nبعد" }));
    assert.ok(r.body.includes("blog-cards"));
    assert.ok(!r.copyText.includes("blog-cards"));
  });

  test("unknown subtype shows as-is; none → null", () => {
    assert.equal(blogSubtypeLabel("weird"), "weird");
    assert.equal(blogSubtypeLabel(null), null);
  });

  test("byline", () => {
    assert.equal(blogByline("30 نوفمبر 2026"), "ريحان · 30 نوفمبر 2026");
    assert.equal(blogByline(""), "ريحان");
  });
});

describe("keys + hrefs", () => {
  test("lists() is the prefix of every list(q); the composer's list() is the unfiltered one", () => {
    assert.deepEqual(myBlogsKeys.list(), ["my-blogs", "list", ""]);
    assert.deepEqual(myBlogsKeys.list("عقد").slice(0, 2), [...myBlogsKeys.lists()]);
    assert.deepEqual(publicBlogKeys.post("t"), ["public-blog", "t"]);
  });

  test("routes", () => {
    assert.equal(blogsHref(), "/blogs");
    assert.equal(blogHref("abc"), "/blogs/abc");
  });
});
