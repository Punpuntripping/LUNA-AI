import assert from "node:assert/strict";
import { test } from "node:test";

import { purchasesIdentity } from "../identity";

test("RevenueCat id = /auth/me purchases_user_id, trimmed", () => {
  assert.equal(purchasesIdentity({ purchases_user_id: " 7f0c2a51-0b4e-4c38-9a77-2d1f5e9b8c10 " }), "7f0c2a51-0b4e-4c38-9a77-2d1f5e9b8c10");
});

test("missing / empty purchases_user_id → null (purchases off), never user_id", () => {
  const legacy = { user_id: "u-1", email: "a@b.c" } as unknown as Parameters<typeof purchasesIdentity>[0];
  assert.equal(purchasesIdentity(legacy), null);
  assert.equal(purchasesIdentity({ purchases_user_id: null }), null);
  assert.equal(purchasesIdentity({ purchases_user_id: "  " }), null);
  assert.equal(purchasesIdentity(null), null);
});
