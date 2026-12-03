/// <reference types="node" />
import assert from "node:assert/strict";
import { describe, test } from "node:test";

import type { TemplateListResponse, UserTemplate } from "@contracts";

import { templateHref, templatesHref } from "../hrefs";
import { templateKeys } from "../keys";
import {
  isTemplateTitleMissing,
  systemCopyRequest,
  templateCardBadges,
  templateCardTitle,
  templateContentPreview,
  templateDeleteCopy,
  templateEditorAccess,
  templateScopeLabel,
  templateSourceLinks,
  validateNewTemplateTitle,
  withoutTemplate,
} from "../templates-model";

// قوالبي — ports of frontend/components/templates/MyTemplatesGrid.tsx,
// CreateTemplateDialog.tsx, TemplateEditor.tsx and TemplateScopeBadge.tsx.

function tpl(over: Partial<UserTemplate> = {}): UserTemplate {
  return {
    template_id: "t1",
    user_id: "u1",
    title: "عقد إيجار",
    content_md: "",
    created_by: "user",
    metadata: {},
    scope: "user",
    subtype: null,
    court: null,
    sources: [],
    created_at: null,
    updated_at: null,
    ...over,
  };
}

describe("templateContentPreview (web contentPreview)", () => {
  test("strips headings, bullets, quotes, emphasis, code and links", () => {
    const md = "# العنوان\n\n- بند **أول**\n> اقتباس\n```\ncode\n```\n[رابط](https://x.y) و ![صورة](a.png)";
    assert.equal(templateContentPreview(md), "العنوان بند أول اقتباس رابط و صورة");
  });

  test("collapses whitespace and trims", () => {
    assert.equal(templateContentPreview("  سطر\n\n\tثانٍ  "), "سطر ثانٍ");
  });

  test("cuts at 220 characters with an ellipsis", () => {
    const long = "ا".repeat(250);
    const out = templateContentPreview(long);
    assert.equal(out.length, 221);
    assert.ok(out.endsWith("…"));
    assert.equal(templateContentPreview("ب".repeat(220)), "ب".repeat(220));
  });

  test("empty body → empty preview", () => {
    assert.equal(templateContentPreview(""), "");
  });
});

describe("card labels", () => {
  test("blank title → «قالب بدون عنوان»", () => {
    assert.equal(templateCardTitle("  "), "قالب بدون عنوان");
    assert.equal(templateCardTitle(null), "قالب بدون عنوان");
    assert.equal(templateCardTitle(" عقد "), "عقد");
  });

  test("scope labels", () => {
    assert.equal(templateScopeLabel("system"), "قالب عام");
    assert.equal(templateScopeLabel("user"), "قالب خاص");
  });

  test("badges: scope, then «من ريحان» only for an agent-made قالب", () => {
    assert.deepEqual(templateCardBadges(tpl()), ["قالب خاص"]);
    assert.deepEqual(templateCardBadges(tpl({ created_by: "agent" })), ["قالب خاص", "من ريحان"]);
    assert.deepEqual(templateCardBadges(tpl({ scope: "system", created_by: "system" })), ["قالب عام"]);
  });
});

describe("templateDeleteCopy", () => {
  test("a قالب خاص is deleted for good", () => {
    const c = templateDeleteCopy(tpl());
    assert.equal(c.title, "حذف القالب؟");
    assert.equal(c.body, "سيُحذف القالب نهائياً ولا يمكن التراجع عن هذا الإجراء.");
    assert.equal(c.confirm, "حذف");
    assert.equal(c.a11y, "حذف القالب «عقد إيجار»");
  });

  test("a قالب عام is only removed from this user's قوالبي", () => {
    const c = templateDeleteCopy(tpl({ scope: "system", title: "" }));
    assert.equal(c.title, "إزالة القالب العام من قوالبك؟");
    assert.equal(c.body, "لن يستخدمه ريحان في كتاباتك بعد الآن.");
    assert.equal(c.confirm, "إزالة");
    assert.equal(c.a11y, "إزالة القالب العام «قالب بدون عنوان» من قوالبك");
  });
});

describe("withoutTemplate (optimistic delete on the unfiltered list)", () => {
  test("drops the one id, keeps the rest in order", () => {
    const prev: TemplateListResponse = { templates: [tpl({ template_id: "a" }), tpl({ template_id: "b" }), tpl({ template_id: "c" })] };
    assert.deepEqual(
      withoutTemplate(prev, "b")?.templates.map((t) => t.template_id),
      ["a", "c"],
    );
  });

  test("no cached list → stays undefined", () => {
    assert.equal(withoutTemplate(undefined, "a"), undefined);
  });
});

describe("«قالب جديد»", () => {
  test("blank → «عنوان القالب مطلوب»", () => {
    assert.deepEqual(validateNewTemplateTitle("   "), { ok: false, error: "عنوان القالب مطلوب" });
  });

  test("trimmed title", () => {
    assert.deepEqual(validateNewTemplateTitle("  قالب عقد  "), { ok: true, title: "قالب عقد" });
  });
});

describe("editor access", () => {
  test("a قالب خاص is editable with the autosave line", () => {
    assert.deepEqual(templateEditorAccess(tpl()), { readOnly: false, showSystemBar: false, showSaveStatus: true });
  });

  test("a قالب عام is read-only, no autosave line, with its bar", () => {
    assert.deepEqual(templateEditorAccess(tpl({ scope: "system" })), { readOnly: true, showSystemBar: true, showSaveStatus: false });
  });

  test("title required", () => {
    assert.equal(isTemplateTitleMissing(" "), true);
    assert.equal(isTemplateTitleMissing("ع"), false);
  });

  test("«انسخ إلى قوالبي» copies title + body", () => {
    assert.deepEqual(systemCopyRequest(tpl({ title: "ت", content_md: "م" })), { title: "ت", content_md: "م" });
  });

  test("sources: numbered from 1, http(s) only, numbering kept", () => {
    assert.deepEqual(templateSourceLinks(["https://a.sa/x", "javascript:alert(1)", "http://b.sa"]), [
      { n: 1, url: "https://a.sa/x" },
      { n: 3, url: "http://b.sa" },
    ]);
  });
});

describe("keys + hrefs", () => {
  test("lists() is the prefix of every list(q)", () => {
    assert.deepEqual(templateKeys.list(), ["templates", "list", ""]);
    assert.deepEqual(templateKeys.list("عقد").slice(0, 2), [...templateKeys.lists()]);
    assert.deepEqual(templateKeys.detail("x"), ["templates", "detail", "x"]);
  });

  test("routes", () => {
    assert.equal(templatesHref(), "/templates");
    assert.equal(templateHref("a b"), "/templates/a%20b");
  });
});
