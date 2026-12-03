/// <reference types="node" />
import assert from "node:assert/strict";
import { describe, test } from "node:test";

import type { SubscriptionState } from "@contracts";

import { formatDate } from "../../../lib/format";
import {
  APPLE_MANAGE_URL,
  BILLING_ISSUE_LINE,
  FREE_PLAN_LABEL,
  GOOGLE_MANAGE_URL,
  hasPlanAbove,
  hasRenewingPlanBelow,
  subscriptionView,
} from "../subscription-model";

const NOW = Date.parse("2026-10-28T10:00:00Z");
const LATER = "2026-11-28T10:00:00Z";
const EARLIER = "2026-10-20T10:00:00Z";
const LATER_AR = formatDate(LATER);

function sub(over: Partial<SubscriptionState> = {}): SubscriptionState {
  return {
    plan_id: "pro",
    plan_name_ar: "الاحترافية",
    expires_at: LATER,
    source: "payment",
    cancellable: true,
    renewal_cancelled_at: null,
    managed_by: "moyasar",
    store_billing_issue: false,
    ...over,
  };
}

describe("subscriptionView", () => {
  test("the date has Arabic words and Latin digits", () => {
    assert.match(LATER_AR, /2026/);
    assert.doesNotMatch(LATER_AR, /[٠-٩]/);
  });

  test("web subscriber: plan, end date, «مُدار من موقع ريحان», no link, no upgrade (O5)", () => {
    const v = subscriptionView(sub(), NOW);
    assert.equal(v.plan, "باقة الاحترافية");
    assert.equal(v.dateLine, `تنتهي في ${LATER_AR}`);
    assert.equal(v.cancelledNote, null);
    assert.equal(v.managedLine, "اشتراكك مُدار من موقع ريحان");
    assert.equal(v.manageUrl, null);
    assert.equal(v.canUpgrade, false);
  });

  test("App Store subscriber: renewal date + «إدارة الاشتراك» to the App Store", () => {
    const v = subscriptionView(sub({ source: "apple", managed_by: "apple", cancellable: false }), NOW);
    assert.equal(v.dateLine, `يتجدد في ${LATER_AR}`);
    assert.equal(v.managedLine, "اشتراكك يُدار من App Store");
    assert.equal(v.manageUrl, APPLE_MANAGE_URL);
    assert.equal(v.canUpgrade, false);
  });

  test("Google Play subscriber: the Play subscriptions screen for this app", () => {
    const v = subscriptionView(sub({ plan_id: "max", plan_name_ar: "القصوى", source: "google", managed_by: "google" }), NOW);
    assert.equal(v.plan, "باقة القصوى");
    assert.equal(v.managedLine, "اشتراكك يُدار من Google Play");
    assert.equal(v.manageUrl, GOOGLE_MANAGE_URL);
    assert.match(v.manageUrl ?? "", /package=com\.rayhanai\.app$/);
  });

  test("a store Basic does not renew: «تنتهي في»", () => {
    const v = subscriptionView(sub({ plan_id: "basic", plan_name_ar: "الأساسية", source: "apple", managed_by: "apple" }), NOW);
    assert.equal(v.dateLine, `تنتهي في ${LATER_AR}`);
  });

  test("renewal cancelled: the web's note instead of the date line", () => {
    const v = subscriptionView(sub({ renewal_cancelled_at: EARLIER }), NOW);
    assert.equal(v.dateLine, null);
    assert.equal(v.cancelledNote, `لن يُجدَّد اشتراكك — تبقى باقتك فعّالة حتى ${LATER_AR} ثم تنتقل إلى الباقة المجانية.`);
  });

  test("store billing issue: the warning line", () => {
    const v = subscriptionView(sub({ source: "apple", managed_by: "apple", store_billing_issue: true }), NOW);
    assert.equal(v.billingIssue, BILLING_ISSUE_LINE);
    assert.equal(subscriptionView(sub(), NOW).billingIssue, null);
  });

  test("no plan / free / an ended term: the free plan, «ترقية الباقة» allowed", () => {
    const none = subscriptionView(
      { plan_id: null, plan_name_ar: null, expires_at: null, source: null, cancellable: false, renewal_cancelled_at: null },
      NOW,
    );
    assert.equal(none.plan, FREE_PLAN_LABEL);
    assert.equal(none.dateLine, null);
    assert.equal(none.managedLine, null);
    assert.equal(none.canUpgrade, true);

    const free = subscriptionView(sub({ plan_id: "free", plan_name_ar: "المجانية", expires_at: null, source: "signup", managed_by: null }), NOW);
    assert.equal(free.plan, FREE_PLAN_LABEL);
    assert.equal(free.canUpgrade, true);

    const ended = subscriptionView(sub({ plan_id: "basic", expires_at: EARLIER, managed_by: null, renewal_cancelled_at: EARLIER }), NOW);
    assert.equal(ended.plan, FREE_PLAN_LABEL);
    assert.equal(ended.dateLine, null);
    assert.equal(ended.cancelledNote, null);
    assert.equal(ended.canUpgrade, true);
  });

  test("a code grant: plan + date, upgrade allowed below Max only", () => {
    const pro = subscriptionView(sub({ source: "code", managed_by: null, cancellable: false }), NOW);
    assert.equal(pro.managedLine, null);
    assert.equal(pro.canUpgrade, true);
    const max = subscriptionView(sub({ plan_id: "max", plan_name_ar: "القصوى", source: "code", managed_by: null }), NOW);
    assert.equal(max.canUpgrade, false);
  });

  test("Pro Plus renews like pro / max (web RENEWING_PLAN_IDS) and shows its server name", () => {
    const store = subscriptionView(
      sub({ plan_id: "pro_plus", plan_name_ar: "الاحترافية بلس", source: "google", managed_by: "google" }),
      NOW,
    );
    assert.equal(store.plan, "باقة الاحترافية بلس");
    assert.equal(store.dateLine, `يتجدد في ${LATER_AR}`);
    assert.equal(store.manageUrl, GOOGLE_MANAGE_URL);
    assert.equal(store.canUpgrade, false);
    // Its usual home: a web (Moyasar) subscription — line only, nothing to tap (O5).
    const web = subscriptionView(sub({ plan_id: "pro_plus", plan_name_ar: "الاحترافية بلس" }), NOW);
    assert.equal(web.dateLine, `تنتهي في ${LATER_AR}`);
    assert.equal(web.managedLine, "اشتراكك مُدار من موقع ريحان");
    assert.equal(web.canUpgrade, false);
  });

  test("«ترقية الباقة» follows the web's price ladder: Max above Pro Plus, nothing above Max or a grant", () => {
    const grant = (plan_id: string) =>
      subscriptionView(sub({ plan_id, plan_name_ar: "باقة", source: "code", managed_by: null, cancellable: false }), NOW);
    assert.equal(grant("basic").canUpgrade, true);
    assert.equal(grant("pro").canUpgrade, true);
    assert.equal(grant("pro_plus").canUpgrade, true);
    assert.equal(grant("max").canUpgrade, false);
    // No card to rank against: the web offers nothing (Basic would be a downgrade).
    assert.equal(grant("marketing_lawyer").canUpgrade, false);
    assert.equal(grant("dev").canUpgrade, false);
  });

  test("hasPlanAbove: web pricingPlansAbove(planId).length > 0", () => {
    assert.equal(hasPlanAbove("basic"), true);
    assert.equal(hasPlanAbove("pro"), true);
    assert.equal(hasPlanAbove("pro_plus"), true);
    assert.equal(hasPlanAbove("max"), false);
    assert.equal(hasPlanAbove("free"), false);
    assert.equal(hasPlanAbove("toString"), false);
    assert.equal(hasPlanAbove(null), false);
  });

  test("an older backend without managed_by: read off source", () => {
    const web = subscriptionView(sub({ managed_by: undefined, store_billing_issue: undefined }), NOW);
    assert.equal(web.managedLine, "اشتراكك مُدار من موقع ريحان");
    assert.equal(web.canUpgrade, false);
    const ended = subscriptionView(sub({ managed_by: undefined, expires_at: EARLIER }), NOW);
    assert.equal(ended.managedLine, null);
    assert.equal(ended.canUpgrade, true);
  });
});

describe("store subscribers: «ترقية الباقة» / «تغيير الباقة» (owner 2026-12-03, app-only)", () => {
  const apple = (planId: string, name = "x") =>
    sub({ plan_id: planId, plan_name_ar: name, source: "apple", managed_by: "apple", cancellable: false });
  const google = (planId: string) => sub({ plan_id: planId, plan_name_ar: "x", source: "google", managed_by: "google" });

  test("upgrade shows on the store that bills the plan, with a plan above it", () => {
    assert.equal(subscriptionView(apple("pro"), NOW, "apple").canUpgrade, true);
    assert.equal(subscriptionView(apple("pro_plus"), NOW, "apple").canUpgrade, true);
    assert.equal(subscriptionView(apple("max"), NOW, "apple").canUpgrade, false);
    assert.equal(subscriptionView(google("pro"), NOW, "google").canUpgrade, true);
    assert.equal(subscriptionView(google("max"), NOW, "google").canUpgrade, false);
  });

  test("never on the other store, nor for a web plan, nor without knowing the device", () => {
    assert.equal(subscriptionView(apple("pro"), NOW, "google").canUpgrade, false);
    assert.equal(subscriptionView(google("pro"), NOW, "apple").canUpgrade, false);
    assert.equal(subscriptionView(apple("pro"), NOW).canUpgrade, false);
    assert.equal(subscriptionView(sub(), NOW, "apple").canUpgrade, false);
  });

  test("«تغيير الباقة»: iPhone + App Store plan with a renewing plan below", () => {
    assert.equal(subscriptionView(apple("max"), NOW, "apple").canChangePlanInStore, true);
    assert.equal(subscriptionView(apple("pro_plus"), NOW, "apple").canChangePlanInStore, true);
    assert.equal(subscriptionView(apple("pro"), NOW, "apple").canChangePlanInStore, false);
    assert.equal(subscriptionView(apple("basic"), NOW, "apple").canChangePlanInStore, false);
    assert.equal(subscriptionView(apple("max"), NOW, "google").canChangePlanInStore, false);
    assert.equal(subscriptionView(google("max"), NOW, "google").canChangePlanInStore, false);
    assert.equal(subscriptionView(sub({ plan_id: "max" }), NOW, "apple").canChangePlanInStore, false);
    assert.equal(subscriptionView(apple("max", "x"), Date.parse("2027-01-01T00:00:00Z"), "apple").canChangePlanInStore, false);
  });

  test("hasRenewingPlanBelow", () => {
    assert.equal(hasRenewingPlanBelow("max"), true);
    assert.equal(hasRenewingPlanBelow("pro_plus"), true);
    assert.equal(hasRenewingPlanBelow("pro"), false);
    assert.equal(hasRenewingPlanBelow("basic"), false);
    assert.equal(hasRenewingPlanBelow("dev"), false);
    assert.equal(hasRenewingPlanBelow(null), false);
  });
});
