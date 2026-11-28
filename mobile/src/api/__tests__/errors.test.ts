/// <reference types="node" />
import assert from "node:assert/strict";
import { describe, test } from "node:test";

import {
  ApiError,
  errorFromBody,
  errorMessage,
  isPaidPlanRequiredError,
  isWiPreviewLockedError,
  MSG_PAID_PLAN_REQUIRED,
} from "../errors";

describe("WI preview lock errors (402 WI_PREVIEW_LOCKED)", () => {
  const detail = "هذا المستند معروض معاينةً في الباقة المجانية، وتعديل نصّه متاح في الباقات المدفوعة.";

  test("recognised from the server envelope; its Arabic message is what the user sees", () => {
    const err = errorFromBody(402, { error: { code: "WI_PREVIEW_LOCKED", message: detail } }, null);
    assert.equal(isWiPreviewLockedError(err), true);
    assert.equal(errorMessage(err), detail);
  });

  test("other refusals and non-API errors are not the preview lock", () => {
    assert.equal(isWiPreviewLockedError(errorFromBody(402, { error: { code: "LIBRARY_QUOTA_EXCEEDED", message: detail } }, null)), false);
    assert.equal(isWiPreviewLockedError(new ApiError({ kind: "network", status: 0, message: "تعذّر" })), false);
    assert.equal(isWiPreviewLockedError(new Error("WI_PREVIEW_LOCKED")), false);
    assert.equal(isWiPreviewLockedError(null), false);
  });
});

describe("paid-only features (403 PAID_PLAN_REQUIRED)", () => {
  const detail = "حفظ المستندات بصيغة PDF أو Word متاح في الباقات المدفوعة. يمكنك نسخ النص.";

  test("recognised from the envelope; the server's Arabic detail is what the user sees", () => {
    const err = errorFromBody(403, { error: { code: "PAID_PLAN_REQUIRED", message: detail, status: 403 }, detail }, null);
    assert.equal(isPaidPlanRequiredError(err), true);
    assert.equal(errorMessage(err), detail);
  });

  test("no Arabic text: the paid-plans line, never the generic «لا تملك صلاحية…»", () => {
    const err = errorFromBody(403, { error: { code: "PAID_PLAN_REQUIRED", message: "Paid plan required" } }, null);
    assert.equal(errorMessage(err), MSG_PAID_PLAN_REQUIRED);
    const other = errorFromBody(403, { error: { code: "FORBIDDEN" } }, null);
    assert.equal(errorMessage(other), "لا تملك صلاحية لتنفيذ هذا الإجراء");
  });

  test("other refusals and non-API errors are not the paid gate", () => {
    assert.equal(isPaidPlanRequiredError(errorFromBody(402, { error: { code: "WI_PREVIEW_LOCKED", message: detail } }, null)), false);
    assert.equal(isPaidPlanRequiredError(new Error("PAID_PLAN_REQUIRED")), false);
    assert.equal(isPaidPlanRequiredError(undefined), false);
  });
});
