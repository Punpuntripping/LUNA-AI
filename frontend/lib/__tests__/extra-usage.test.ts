import assert from "node:assert/strict";
import { test } from "node:test";

import {
  bindingWindow,
  extraUsageBarView,
  extraUsageNoticeExpired,
  extraUsageNoticeFromEvent,
  extraUsageNoticeFromReport,
  extraUsageNoticeText,
  formatGrantedPoints,
  formatRemainingPoints,
} from "../extra-usage";
import type { UsageBar, UsageReport } from "../../types";

/**
 * «الاستخدام الإضافي» — the composer notice and the third usage bar
 * (.claude/plans/yearly_and_extra_usage.md §4).
 *
 * Run:  cd frontend && npx tsx --test lib/__tests__/extra-usage.test.ts
 */

const AT = Date.parse("2026-12-08T10:00:00Z");

test("the session notice reads exactly as §4", () => {
  const notice = extraUsageNoticeFromEvent(
    {
      period: "session",
      remaining_points: 35,
      granted_points: 50,
      expires_at: "2027-12-08T12:00:00Z",
      resets_at: "2026-12-08T14:00:00Z",
    },
    AT,
  );
  assert.ok(notice);
  assert.equal(
    extraUsageNoticeText(notice),
    "انتهى حدّ الـ 5 ساعات — رسائلك الآن من الاستخدام الإضافي (متبقٍّ 35 من 50)",
  );
  assert.equal(notice.resetsAt, "2026-12-08T14:00:00Z");
  assert.equal(notice.at, AT);
});

test("the weekly notice", () => {
  const notice = extraUsageNoticeFromEvent(
    { period: "weekly", remaining_points: 120.4, granted_points: 125 },
    AT,
  );
  assert.ok(notice);
  assert.equal(
    extraUsageNoticeText(notice),
    "انتهى الحدّ الأسبوعي — رسائلك الآن من الاستخدام الإضافي (متبقٍّ 120 من 125)",
  );
  assert.equal(notice.resetsAt, null);
});

test("an unknown period keeps the notice with the generic head", () => {
  const notice = extraUsageNoticeFromEvent(
    { period: "monthly", remaining_points: 10, granted_points: 50 },
    AT,
  );
  assert.ok(notice);
  assert.match(extraUsageNoticeText(notice), /^انتهى حدّ الاستخدام — /);
});

test("an unusable payload is no notice", () => {
  assert.equal(extraUsageNoticeFromEvent(null, AT), null);
  assert.equal(extraUsageNoticeFromEvent({ period: "session" }, AT), null);
  assert.equal(
    extraUsageNoticeFromEvent(
      { period: "session", remaining_points: 5, granted_points: 0 },
      AT,
    ),
    null,
  );
  assert.equal(
    extraUsageNoticeFromEvent(
      { period: "session", remaining_points: "5", granted_points: 50 },
      AT,
    ),
    null,
  );
});

test("points: whole numbers, remaining rounded DOWN, a sliver is «أقل من 1»", () => {
  assert.equal(formatRemainingPoints(34.99), "34");
  assert.equal(formatRemainingPoints(35), "35");
  assert.equal(formatRemainingPoints(0.4), "أقل من 1");
  assert.equal(formatRemainingPoints(0), "0");
  assert.equal(formatRemainingPoints(-2), "0");
  assert.equal(formatRemainingPoints(1234.5), "1,234");
  assert.equal(formatGrantedPoints(140.4), "140");
  assert.equal(formatGrantedPoints(250), "250");
});

function bar(used: number, limit: number | null, resets: string | null): UsageBar {
  return {
    used,
    limit,
    pct: limit ? Math.round((used / limit) * 100) : 0,
    resets_at: resets,
  };
}

function report(over: Partial<UsageReport> = {}): UsageReport {
  return {
    locked: false,
    plan: null,
    points: {
      session: bar(20, 20, "2026-12-08T14:00:00Z"),
      weekly: bar(60, 100, "2026-12-12T09:00:00Z"),
      monthly: null,
    },
    ocr: { monthly: null },
    web: { monthly: null },
    extra: {
      granted_points: 50,
      remaining_points: 35,
      expires_at: "2027-12-08T12:00:00Z",
      active: true,
    },
    ...over,
  };
}

test("on load: active → the notice, naming the used-up window", () => {
  const notice = extraUsageNoticeFromReport(report(), AT);
  assert.ok(notice);
  assert.equal(notice.period, "session");
  assert.equal(notice.resetsAt, "2026-12-08T14:00:00Z");
  assert.equal(
    extraUsageNoticeText(notice),
    "انتهى حدّ الـ 5 ساعات — رسائلك الآن من الاستخدام الإضافي (متبقٍّ 35 من 50)",
  );
});

test("on load: inactive, null or absent extra → no notice", () => {
  assert.equal(
    extraUsageNoticeFromReport(
      report({
        extra: {
          granted_points: 50,
          remaining_points: 50,
          expires_at: "2027-12-08T12:00:00Z",
          active: false,
        },
      }),
      AT,
    ),
    null,
  );
  assert.equal(extraUsageNoticeFromReport(report({ extra: null }), AT), null);
  assert.equal(extraUsageNoticeFromReport(report({ extra: undefined }), AT), null);
  assert.equal(extraUsageNoticeFromReport(undefined, AT), null);
});

test("binding window = the one that frees up LAST (the server's rule)", () => {
  const both = report({
    points: {
      session: bar(20, 20, "2026-12-08T14:00:00Z"),
      weekly: bar(100, 100, "2026-12-12T09:00:00Z"),
      monthly: null,
    },
  });
  assert.deepEqual(bindingWindow(both), {
    period: "weekly",
    resetsAt: "2026-12-12T09:00:00Z",
  });
  // Unlimited / unmet windows never bind.
  assert.equal(
    bindingWindow(
      report({
        points: {
          session: bar(5, null, null),
          weekly: bar(60, 100, null),
          monthly: null,
        },
      }),
    ),
    null,
  );
});

test("on load: the server's period / resets_at win over the bars", () => {
  const base = report();
  const notice = extraUsageNoticeFromReport(
    report({
      extra: {
        ...base.extra!,
        period: "weekly",
        resets_at: "2026-12-12T09:00:00Z",
      },
    }),
    AT,
  );
  assert.ok(notice);
  assert.equal(notice.period, "weekly");
  assert.equal(notice.resetsAt, "2026-12-12T09:00:00Z");
  // An unknown value from the server falls back to the bars.
  const fallback = extraUsageNoticeFromReport(
    report({
      extra: { ...base.extra!, period: "monthly" as never, resets_at: null },
    }),
    AT,
  );
  assert.equal(fallback?.period, "session");
});

test("binding window: a tie goes to the session (the server's rule)", () => {
  const tie = report({
    points: {
      session: bar(20, 20, "2026-12-08T14:00:00Z"),
      weekly: bar(100, 100, "2026-12-08T14:00:00Z"),
      monthly: null,
    },
  });
  assert.equal(bindingWindow(tie)?.period, "session");
});

test("the notice clears once its window has reset", () => {
  const notice = extraUsageNoticeFromReport(report(), AT);
  assert.ok(notice);
  assert.equal(extraUsageNoticeExpired(notice, AT), false);
  assert.equal(
    extraUsageNoticeExpired(notice, Date.parse("2026-12-08T14:00:01Z")),
    true,
  );
  assert.equal(extraUsageNoticeExpired({ ...notice, resetsAt: null }, AT), false);
});

test("third bar: remaining of granted, valid-until date, fills as spent", () => {
  const view = extraUsageBarView(report().extra);
  assert.ok(view);
  assert.equal(view.summary, "متبقٍّ 35 من 50 نقطة");
  assert.equal(view.usedPct, 30);
  assert.equal(view.validUntil, "صالح حتى 8 ديسمبر 2027");
  assert.doesNotMatch(view.summary + view.validUntil, /[٠-٩]/);
});

test("third bar: hidden without a balance; no date without an expiry", () => {
  assert.equal(extraUsageBarView(null), null);
  assert.equal(extraUsageBarView(undefined), null);
  assert.equal(
    extraUsageBarView({
      granted_points: 0,
      remaining_points: 0,
      expires_at: null,
      active: false,
    }),
    null,
  );
  const spent = extraUsageBarView({
    granted_points: 50,
    remaining_points: 0,
    expires_at: null,
    active: false,
  });
  assert.ok(spent);
  assert.equal(spent.usedPct, 100);
  assert.equal(spent.validUntil, null);
  assert.equal(spent.summary, "متبقٍّ 0 من 50 نقطة");
});
