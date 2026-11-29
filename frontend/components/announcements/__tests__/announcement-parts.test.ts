import assert from "node:assert/strict";
import { test } from "node:test";

import {
  announcementArt,
  isInAppPath,
  splitAnnouncementBody,
} from "../announcement-parts";

/**
 * «رسائل ريحان» layout rules (announcement-parts.ts): which lines become tiles,
 * which links stay in the app, and which message gets a drawing.
 *
 * Run:  cd frontend && npx tsx --test components/announcements/__tests__/*.test.ts
 */

const DEMO = "/chat/eec19452-5efc-4953-9587-322c12194342";
const GUIDE = "/learn/comprehensive-search";

const L1 = "في ريحان نطمح دايماً لتحسين تجربتكم، عشان كذا نقدّم لكم «البحث الشامل».";
const L2 =
  "أرفق حكمك أو أدلتك أو قراراتك، فيقرؤها ريحان ويقسّمها إلى أقسام، ويستخرج خيوطها، ثم يجري عدة أبحاث عميقة معاً ويجمعها في تقرير واحد: نقاط قوتك، ونقاط خصمك، وقوة كل نقطة.";
const L3 = `[شوف مثالاً كاملاً في المحادثة التجريبية](${DEMO})`;
const L4 = `[واقرأ كيف يعمل وكم تكلّف كل مرحلة](${GUIDE})`;
const L5 = "متاح في باقات الاحترافية، والاحترافية بلس، والقصوى.";

/** The «البحث الشامل» message as it will be inserted. */
const SHAMIL_BODY = [L1, "", L2, "", L3, L4, "", L5].join("\n");

/** The first message (migration 190), with its single link button. */
const FIRST_BODY = [
  "طورنا ريحان من ناحية زمن الاستجابة والجودة",
  "",
  "استعملنا نماذج أحسن وأسرع لخدمتكم مع تحسن معتبر بجودة الإجابات، التحسن طال جميع الوكلاء الأساسيين: الباحث والكاتب",
  "",
  "مثال: الباحث المعمق كان يخلص في 3-5 دقائق",
  "صار يخلص في 1 ونص إلى 3 ونص دقيقة",
  "",
  "والقصوى من 75 و 375 إلى 100 نقطة للجلسة و 500 أسبوعياً",
].join("\n");
const FIRST = {
  body_md: FIRST_BODY,
  link_label: "سياسة حد الاستخدام",
  link_url: "/learn/usage-limits",
};

function body(md: string) {
  return { body_md: md, link_label: null, link_url: null };
}

// --- Tile lines vs text vs footer ------------------------------------------

test("the «البحث الشامل» body: two paragraphs of text, two tiles in order, the plans line as the note", () => {
  const parts = splitAnnouncementBody(body(SHAMIL_BODY));
  assert.equal(parts.lead, `${L1}\n\n${L2}`);
  assert.deepEqual(parts.actions, [
    { label: "شوف مثالاً كاملاً في المحادثة التجريبية", href: DEMO },
    { label: "واقرأ كيف يعمل وكم تكلّف كل مرحلة", href: GUIDE },
  ]);
  assert.equal(parts.note, L5);
});

test("the same five lines with single newlines only are read the same way", () => {
  const parts = splitAnnouncementBody(body([L1, L2, L3, L4, L5].join("\n")));
  assert.equal(parts.lead, `${L1}\n${L2}`);
  assert.deepEqual(
    parts.actions.map((a) => a.href),
    [DEMO, GUIDE],
  );
  assert.equal(parts.note, L5);
});

test("a blank line between two link lines keeps them in one run of tiles", () => {
  const parts = splitAnnouncementBody(body([L1, "", L3, "", L4, "", L5].join("\n")));
  assert.equal(parts.actions.length, 2);
  assert.equal(parts.note, L5);
});

test("a link inside a sentence stays in the text; only a line that is nothing but a link is a tile", () => {
  const md = `اقرأ [الدليل](${GUIDE}) قبل البدء.`;
  const parts = splitAnnouncementBody(body(md));
  assert.equal(parts.lead, md);
  assert.deepEqual(parts.actions, []);
  assert.equal(parts.note, "");
});

test("once the note starts, a later link line stays in the note", () => {
  const parts = splitAnnouncementBody(body([L1, L3, L5, L4].join("\n")));
  assert.deepEqual(
    parts.actions.map((a) => a.href),
    [DEMO],
  );
  assert.equal(parts.note, `${L5}\n${L4}`);
});

test("the link button (link_label + link_url) comes after the body's tiles", () => {
  const parts = splitAnnouncementBody({ ...FIRST, body_md: [L1, L3].join("\n") });
  assert.deepEqual(
    parts.actions.map((a) => a.href),
    [DEMO, "/learn/usage-limits"],
  );
});

// --- In-app vs external ----------------------------------------------------

test("in-app path: one leading slash only", () => {
  assert.equal(isInAppPath("/learn/comprehensive-search"), true);
  assert.equal(isInAppPath(DEMO), true);
  assert.equal(isInAppPath("/"), true);
  assert.equal(isInAppPath("https://rayhanai.com/learn"), false);
  assert.equal(isInAppPath("//evil.example"), false);
  assert.equal(isInAppPath("/\\evil.example"), false);
  assert.equal(isInAppPath("learn/usage-limits"), false);
});

test("a `/` or `https` link line is a tile; `//`, `/\\` and `http:` lines stay as text", () => {
  const lines = [
    "[داخل التطبيق](/pricing)",
    "[موقع خارجي](https://example.com/a)",
    "[مضيف آخر](//evil.example)",
    "[مضيف آخر](/\\evil.example)",
    "[غير آمن](http://example.com)",
  ];
  for (const line of lines.slice(0, 2)) {
    assert.equal(splitAnnouncementBody(body(line)).actions.length, 1, line);
  }
  for (const line of lines.slice(2)) {
    const parts = splitAnnouncementBody(body(line));
    assert.deepEqual(parts.actions, [], line);
    assert.equal(parts.lead, line, line);
  }
});

// --- The old message renders as before -------------------------------------

test("the first message: its whole body is the text, line for line, and its link button is the only tile", () => {
  const parts = splitAnnouncementBody(FIRST);
  assert.equal(parts.lead, FIRST_BODY);
  assert.deepEqual(parts.actions, [{ label: "سياسة حد الاستخدام", href: "/learn/usage-limits" }]);
  assert.equal(parts.note, "");
});

test("a message with no links at all is all text, no tiles, no note", () => {
  const parts = splitAnnouncementBody(body("سطر أول\nسطر ثانٍ"));
  assert.deepEqual(parts, { lead: "سطر أول\nسطر ثانٍ", actions: [], note: "" });
});

// --- The drawing belongs to «البحث الشامل» only ----------------------------

test("drawing ON for a body that links to /learn/comprehensive-search", () => {
  assert.equal(announcementArt(body(SHAMIL_BODY)), "comprehensive-search");
  assert.equal(announcementArt(body(`[الدليل](${GUIDE}?from=msg#stages)`)), "comprehensive-search");
  assert.equal(announcementArt(body(`[الدليل](${GUIDE}/)`)), "comprehensive-search");
  assert.equal(announcementArt(body(`اقرأ [الدليل](${GUIDE}) أولاً.`)), "comprehensive-search");
});

test("drawing OFF for every other message", () => {
  assert.equal(announcementArt(FIRST), null);
  assert.equal(announcementArt(body("لا روابط هنا.")), null);
  assert.equal(announcementArt(body(L3)), null);
  assert.equal(announcementArt(body("[دليل آخر](/learn/comprehensive-search-v2)")), null);
  assert.equal(announcementArt(body("/learn/comprehensive-search مكتوب نصاً بلا رابط")), null);
  // Only the body counts — not the link button.
  const buttonOnly = { ...FIRST, body_md: "نص", link_url: GUIDE };
  assert.equal(announcementArt(buttonOnly), null);
});
