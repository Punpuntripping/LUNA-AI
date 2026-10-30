/// <reference types="node" />
import assert from "node:assert/strict";
import { describe, test } from "node:test";

// The SDK's own enum (pure TS, no React Native) — the table below must match it.
import { PURCHASES_ERROR_CODE } from "@revenuecat/purchases-typescript-internal";

import {
  describePurchaseError,
  describeRestoreError,
  PURCHASE_ERROR_CODES,
  PURCHASE_MESSAGES,
  purchaseErrorCode,
} from "../purchase-errors";

const err = (code: string, extra: Record<string, unknown> = {}) => ({ code, message: "Purchase was cancelled.", ...extra });

describe("purchase error codes", () => {
  test("the app's table equals react-native-purchases' PURCHASES_ERROR_CODE", () => {
    for (const [name, value] of Object.entries(PURCHASE_ERROR_CODES)) {
      assert.equal(PURCHASES_ERROR_CODE[name as keyof typeof PURCHASES_ERROR_CODE], value, name);
    }
  });

  test("code parsing: digit strings and integers only", () => {
    assert.equal(purchaseErrorCode(err("10")), "10");
    assert.equal(purchaseErrorCode({ code: 6 }), "6");
    assert.equal(purchaseErrorCode({ code: "E_NETWORK" }), null);
    assert.equal(purchaseErrorCode("boom"), null);
    assert.equal(purchaseErrorCode(null), null);
  });
});

describe("purchase errors → Arabic", () => {
  test("a user cancel is silent (code 1, or userCancelled)", () => {
    assert.deepEqual(describePurchaseError(err("1")), { kind: "cancelled" });
    assert.deepEqual(describePurchaseError(err("2", { userCancelled: true })), { kind: "cancelled" });
  });

  test("the mapped codes", () => {
    const msg = (code: string) => (describePurchaseError(err(code)) as { message: string }).message;
    assert.equal(msg("10"), PURCHASE_MESSAGES.network);
    assert.equal(msg("35"), PURCHASE_MESSAGES.network);
    assert.equal(msg("2"), PURCHASE_MESSAGES.store);
    assert.equal(msg("20"), "الدفع قيد المراجعة — سيُفعَّل اشتراكك عند اكتماله");
    assert.equal(msg("3"), PURCHASE_MESSAGES.notAllowed);
    assert.match(msg("6"), /«استعادة المشتريات»/);
    assert.equal(msg("7"), PURCHASE_MESSAGES.otherAccount);
    assert.equal(msg("40"), PURCHASE_MESSAGES.otherAccount);
    assert.equal(msg("34"), PURCHASE_MESSAGES.offerUnavailable);
    assert.equal(msg("23"), "الاشتراك من التطبيق غير متاح حالياً");
  });

  test("anything else → the generic Arabic line, never the SDK's English", () => {
    for (const e of [err("0"), err("42"), new Error("Native module (RNPurchases) not found"), "x", undefined]) {
      const out = describePurchaseError(e);
      assert.deepEqual(out, { kind: "error", message: PURCHASE_MESSAGES.generic });
    }
  });

  test("every message is Arabic with no English words", () => {
    for (const m of Object.values(PURCHASE_MESSAGES)) {
      assert.match(m, /[؀-ۿ]/);
      assert.doesNotMatch(m, /[A-Za-z]/);
    }
  });

  test("restore: cancel → nothing, generic → the restore line, specific codes kept", () => {
    assert.equal(describeRestoreError(err("1")), null);
    assert.equal(describeRestoreError(err("0")), PURCHASE_MESSAGES.restoreGeneric);
    assert.equal(describeRestoreError(err("10")), PURCHASE_MESSAGES.network);
    assert.equal(describeRestoreError(err("7")), PURCHASE_MESSAGES.otherAccount);
  });
});
