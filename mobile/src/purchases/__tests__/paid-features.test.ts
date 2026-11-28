/// <reference types="node" />
import assert from "node:assert/strict";
import { describe, test } from "node:test";

import type { Reference, SSEPaidFeatureGated } from "@contracts";

import { MSG_PAID_PLAN_REQUIRED } from "../../api/errors";
import type { ChatNotice } from "../../chat/stream-store";
import { parsePaywallReason } from "../catalog";
import {
  createPaidWallTracker,
  hasPaidFeatures,
  isSameRefusal,
  PAID_FEATURE_COPY,
  PAID_LOCKED_HINT,
  paidFeatureOf,
  paidLockedCount,
  paidLockedReferencesLine,
  parsePaidFeature,
  showsPaidLockedReferences,
  sourcesCountLabel,
} from "../paid-features";

function refusal(over: Partial<SSEPaidFeatureGated> = {}): SSEPaidFeatureGated {
  return {
    feature: "writer",
    plan_id: "free",
    upgrade_options: ["basic", "pro", "pro_plus", "max"],
    message_ar: "كتابة المستندات متاحة في الباقات المدفوعة.",
    ...over,
  };
}

describe("paid features", () => {
  test("only an explicit `false` locks (web usePaidFeatures): unknown is allowed", () => {
    assert.equal(hasPaidFeatures({ paid_features: false }), false);
    assert.equal(hasPaidFeatures({ paid_features: true }), true);
    assert.equal(hasPaidFeatures({ paid_features: null }), true);
    assert.equal(hasPaidFeatures({}), true);
    assert.equal(hasPaidFeatures(null), true);
    assert.equal(hasPaidFeatures(undefined), true);
  });

  test("feature names: the three known ones; anything else → null, and the writer's copy as the web falls back", () => {
    assert.equal(parsePaidFeature("export"), "export");
    assert.equal(parsePaidFeature(["sources", "writer"]), "sources");
    assert.equal(parsePaidFeature("pdf"), null);
    assert.equal(parsePaidFeature(undefined), null);
    assert.equal(paidFeatureOf("sources"), "sources");
    assert.equal(paidFeatureOf("something_new"), "writer");
    assert.equal(paidFeatureOf(undefined), "writer");
  });

  test("every feature has an Arabic title and lead, no Arabic-Indic digits", () => {
    for (const copy of Object.values(PAID_FEATURE_COPY)) {
      assert.match(copy.title, /[؀-ۿ]/);
      assert.match(copy.message, /الباقات المدفوعة/);
      assert.doesNotMatch(copy.title + copy.message, /[٠-٩]/);
    }
  });

  test("the locked export hint is ExportMenu's (and the errors fallback)", () => {
    assert.equal(PAID_LOCKED_HINT, "متاح في الباقات المدفوعة");
    assert.equal(PAID_LOCKED_HINT, MSG_PAID_PLAN_REQUIRED);
  });

  test("the paywall accepts the `paid_feature` reason", () => {
    assert.equal(parsePaywallReason("paid_feature"), "paid_feature");
    assert.equal(parsePaywallReason(["paid_feature"]), "paid_feature");
    assert.equal(parsePaywallReason("paid"), null);
  });
});

describe("paid-locked «المراجع»", () => {
  test("the count: a positive whole number, else 0", () => {
    assert.equal(paidLockedCount({ paid_locked_count: 7 }), 7);
    assert.equal(paidLockedCount({ paid_locked_count: 0 }), 0);
    assert.equal(paidLockedCount({ paid_locked_count: -2 }), 0);
    assert.equal(paidLockedCount({ paid_locked_count: Number.NaN }), 0);
    assert.equal(paidLockedCount({}), 0);
    assert.equal(paidLockedCount(undefined), 0);
  });

  test("the card replaces the list only when the list is empty and sources were withheld (ReferencePanel)", () => {
    assert.equal(showsPaidLockedReferences({ references: [], paid_locked_count: 4 }), true);
    assert.equal(showsPaidLockedReferences({ references: [], paid_locked_count: 0 }), false);
    assert.equal(showsPaidLockedReferences({ references: [] }), false);
    const one = { n: 1 } as unknown as Reference;
    assert.equal(showsPaidLockedReferences({ references: [one], paid_locked_count: 4 }), false);
    assert.equal(showsPaidLockedReferences(undefined), false);
  });

  test("count words, Latin digits (web sourcesCountLabel)", () => {
    assert.equal(sourcesCountLabel(1), "مصدر واحد");
    assert.equal(sourcesCountLabel(2), "مصدران");
    assert.equal(sourcesCountLabel(3), "3 مصادر");
    assert.equal(sourcesCountLabel(10), "10 مصادر");
    assert.equal(sourcesCountLabel(11), "11 مصدراً");
    assert.equal(sourcesCountLabel(104), "104 مصدراً");
  });

  test("the card line", () => {
    assert.equal(paidLockedReferencesLine(2), "يستند هذا المستند إلى مصدران. عرض المصادر متاح في الباقات المدفوعة.");
    assert.equal(paidLockedReferencesLine(12), "يستند هذا المستند إلى 12 مصدراً. عرض المصادر متاح في الباقات المدفوعة.");
  });
});

describe("the plans on each NEW refusal (web QuotaBanner paidShownFor)", () => {
  test("a refusal is owed the plans once; a fresh event is a new refusal", () => {
    const tracker = createPaidWallTracker();
    const first = refusal();
    const notice: ChatNotice = { kind: "paid_feature_gated", info: first };
    assert.equal(tracker.pending(notice), first);
    assert.equal(tracker.pending(notice), first, "pending does not consume");
    tracker.markShown(first);
    assert.equal(tracker.pending(notice), null);
    // Same words, new SSE event → a new object → shown again.
    const again = refusal();
    assert.equal(tracker.pending({ kind: "paid_feature_gated", info: again }), again);
  });

  test("other notices and no notice owe nothing", () => {
    const tracker = createPaidWallTracker();
    assert.equal(tracker.pending(null), null);
    assert.equal(tracker.pending(undefined), null);
    assert.equal(tracker.pending({ kind: "duplicate", detail: "أُرسلت" }), null);
  });

  test("still the same refusal? (not dismissed or replaced before it could open)", () => {
    const info = refusal();
    assert.equal(isSameRefusal({ kind: "paid_feature_gated", info }, info), true);
    assert.equal(isSameRefusal({ kind: "paid_feature_gated", info: refusal() }, info), false);
    assert.equal(isSameRefusal(null, info), false);
    assert.equal(isSameRefusal({ kind: "duplicate", detail: "x" }, info), false);
  });
});
