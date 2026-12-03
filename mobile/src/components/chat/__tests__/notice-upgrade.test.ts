/// <reference types="node" />
import assert from "node:assert/strict";
import { describe, test } from "node:test";

import type { SSEDeepSearchGated, SSEPaidFeatureGated, SSEParallelLimit, SSEQuotaExceeded } from "@contracts";

import { noticeUpgrade, noticeUpgradeTestId } from "../notice-upgrade";

function quota(over: Partial<SSEQuotaExceeded> = {}): SSEQuotaExceeded {
  return {
    meter: "plan",
    period: "daily",
    used: 20,
    limit: 20,
    resets_at: "2026-10-29T00:00:00Z",
    message_ar: "وصلت إلى الحد اليومي",
    plan_id: "pro",
    upgrade_options: ["max"],
    ...over,
  };
}

function parallel(upgrade_plan: "max" | null): SSEParallelLimit {
  return { detail: "وصلت إلى الحد", limit: 1, running: 1, running_conversation_ids: ["a"], upgrade_plan };
}

describe("noticeUpgrade", () => {
  test("a paying user who ran a window down: «ترقية الباقة» → quota", () => {
    assert.deepEqual(noticeUpgrade({ kind: "quota", info: quota() }), { label: "ترقية الباقة", reason: "quota" });
  });

  test("a free user: «عرض الباقات» (web QuotaBanner)", () => {
    assert.deepEqual(noticeUpgrade({ kind: "quota", info: quota({ plan_id: "free", upgrade_options: ["pro", "max"] }) }), {
      label: "عرض الباقات",
      reason: "quota",
    });
  });

  test("nothing that would unblock the send → no action", () => {
    assert.equal(noticeUpgrade({ kind: "quota", info: quota({ upgrade_options: [] }) }), null);
    assert.equal(noticeUpgrade({ kind: "quota", info: quota({ upgrade_options: undefined }) }), null);
  });

  test("a parallel reserve is not a limit — no pitch", () => {
    assert.equal(noticeUpgrade({ kind: "quota", info: quota({ reason: "parallel_reserve", detail: "انتظر" }) }), null);
  });

  test("parallel limit offers Max only when Max lifts the cap", () => {
    assert.deepEqual(noticeUpgrade({ kind: "parallel_limit", info: parallel("max") }), {
      label: "عرض باقة «القصوى»",
      reason: "parallel_limit",
    });
    assert.equal(noticeUpgrade({ kind: "parallel_limit", info: parallel(null) }), null);
  });

  test("a duplicate send sells nothing", () => {
    assert.equal(noticeUpgrade({ kind: "duplicate", detail: "أُرسلت" }), null);
  });

  test("a started free trial sells nothing (migration 253)", () => {
    const info = { plan_id: "marketing_lawyer_3", expires_at: "2026-12-06T10:00:00Z", days: 3, message_ar: "بدأت تجربتك المجانية — 3 أيام" };
    assert.equal(noticeUpgrade({ kind: "free_trial_started", info }), null);
  });

  test("the deep-search plan gate offers a plan only when one clears it (web QuotaBanner)", () => {
    const gate = (over: Partial<SSEDeepSearchGated> = {}): SSEDeepSearchGated => ({
      reason: "free_limit",
      plan_id: "free",
      upgrade_options: ["pro"],
      resets_at: null,
      message_ar: "استنفدت البحث العميق",
      ...over,
    } as SSEDeepSearchGated);
    assert.deepEqual(noticeUpgrade({ kind: "deep_search_gated", info: gate() }), {
      label: "عرض الباقات",
      reason: "quota",
    });
    assert.deepEqual(noticeUpgrade({ kind: "deep_search_gated", info: gate({ plan_id: "pro", upgrade_options: ["max"] }) }), {
      label: "ترقية الباقة",
      reason: "quota",
    });
    assert.equal(noticeUpgrade({ kind: "deep_search_gated", info: gate({ upgrade_options: [] }) }), null);
  });

  test("a paid-only refusal always offers «عرض الباقات» → paid_feature (web QuotaBanner)", () => {
    const info: SSEPaidFeatureGated = {
      feature: "writer",
      plan_id: "free",
      upgrade_options: ["basic", "pro", "max"],
      message_ar: "كتابة المستندات متاحة في الباقات المدفوعة.",
    };
    assert.deepEqual(noticeUpgrade({ kind: "paid_feature_gated", info }), { label: "عرض الباقات", reason: "paid_feature" });
    assert.deepEqual(noticeUpgrade({ kind: "paid_feature_gated", info: { ...info, plan_id: "marketing_x", upgrade_options: [] } }), {
      label: "عرض الباقات",
      reason: "paid_feature",
    });
  });

  test("test ids are the web QuotaBanner's, one per refusal", () => {
    assert.equal(noticeUpgradeTestId("quota"), "quota-upgrade-open");
    assert.equal(noticeUpgradeTestId("parallel_limit"), "parallel-limit-upgrade");
    assert.equal(noticeUpgradeTestId("paid_feature"), "paid-feature-open");
  });
});
