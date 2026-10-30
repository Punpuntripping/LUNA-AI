/// <reference types="node" />
import assert from "node:assert/strict";
import { describe, test } from "node:test";

import { isWebCheckoutUrl } from "../web-checkout-links";

describe("isWebCheckoutUrl", () => {
  test("the pricing and checkout pages on the site's hosts", () => {
    assert.equal(isWebCheckoutUrl("https://rayhanai.com/pricing"), true);
    assert.equal(isWebCheckoutUrl("https://www.rayhanai.com/pricing"), true);
    assert.equal(isWebCheckoutUrl("https://rayhanai.com/pay"), true);
    assert.equal(isWebCheckoutUrl("https://rayhanai.com/pay/pro"), true);
    assert.equal(isWebCheckoutUrl("https://rayhanai.com/pay/callback?id=1"), true);
    assert.equal(isWebCheckoutUrl("http://www.rayhanai.com/pricing"), true);
  });

  test("query, hash, trailing slash, port and case do not matter", () => {
    assert.equal(isWebCheckoutUrl("https://rayhanai.com/pricing?plan=max#top"), true);
    assert.equal(isWebCheckoutUrl("https://rayhanai.com/pricing/"), true);
    assert.equal(isWebCheckoutUrl("https://rayhanai.com/pricing#faq"), true);
    assert.equal(isWebCheckoutUrl("https://RayhanAI.COM/pricing"), true);
    assert.equal(isWebCheckoutUrl("https://rayhanai.com:443/pay/max"), true);
    assert.equal(isWebCheckoutUrl("https://rayhanai.com./pricing"), true);
    assert.equal(isWebCheckoutUrl("  https://rayhanai.com/Pricing  "), true);
  });

  test("paths a browser would still resolve to checkout", () => {
    assert.equal(isWebCheckoutUrl("https://rayhanai.com/learn/../pricing"), true);
    assert.equal(isWebCheckoutUrl("https://rayhanai.com//pay//pro"), true);
    assert.equal(isWebCheckoutUrl("https://rayhanai.com/%70ricing"), true);
    assert.equal(isWebCheckoutUrl("https://rayhanai.com\\pay"), true);
    assert.equal(isWebCheckoutUrl("https://evil.example@rayhanai.com/pricing"), true);
  });

  test("terms pages and other site pages stay allowed", () => {
    assert.equal(isWebCheckoutUrl("https://rayhanai.com/promo-terms"), false);
    assert.equal(isWebCheckoutUrl("https://rayhanai.com/terms"), false);
    assert.equal(isWebCheckoutUrl("https://rayhanai.com/privacy"), false);
    assert.equal(isWebCheckoutUrl("https://rayhanai.com/learn/usage-limits"), false);
    assert.equal(isWebCheckoutUrl("https://rayhanai.com/"), false);
    assert.equal(isWebCheckoutUrl("https://rayhanai.com"), false);
    assert.equal(isWebCheckoutUrl("https://rayhanai.com/payments"), false);
    assert.equal(isWebCheckoutUrl("https://rayhanai.com/pricingx"), false);
    assert.equal(isWebCheckoutUrl("https://rayhanai.com/blog/pricing"), false);
    assert.equal(isWebCheckoutUrl("https://rayhanai.com/learn?next=/pricing"), false);
  });

  test("other hosts and non-http links are not the web checkout", () => {
    assert.equal(isWebCheckoutUrl("https://example.com/pricing"), false);
    assert.equal(isWebCheckoutUrl("https://rayhanai.com.evil.example/pricing"), false);
    assert.equal(isWebCheckoutUrl("https://rayhanai.com@evil.example/pricing"), false);
    assert.equal(isWebCheckoutUrl("https://api.rayhanai.com/pricing"), false);
    assert.equal(isWebCheckoutUrl("/pricing"), false);
    assert.equal(isWebCheckoutUrl("mailto:x@rayhanai.com"), false);
    assert.equal(isWebCheckoutUrl(""), false);
  });
});

test("the Railway origin of the site and any Moyasar page count as checkout", () => {
  assert.equal(isWebCheckoutUrl("https://luna-frontend-production-1124.up.railway.app/pay/pro"), true);
  assert.equal(isWebCheckoutUrl("https://luna-frontend-production-1124.up.railway.app/terms"), false);
  assert.equal(isWebCheckoutUrl("https://checkout.moyasar.com/abc"), true);
  assert.equal(isWebCheckoutUrl("https://moyasar.com/"), true);
  assert.equal(isWebCheckoutUrl("https://notmoyasar.com/"), false);
});
