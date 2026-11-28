/// <reference types="node" />
import assert from "node:assert/strict";
import { describe, test } from "node:test";

import { citationNumber, isExternalHref, linkTarget } from "../links";

describe("citationNumber / isExternalHref", () => {
  test("cite:N → N, anything else → null", () => {
    assert.equal(citationNumber("cite:4"), 4);
    assert.equal(citationNumber(" cite:17 "), 17);
    assert.equal(citationNumber("cite:0"), null);
    assert.equal(citationNumber("https://rayhanai.com"), null);
  });

  test("only http(s) is external", () => {
    assert.equal(isExternalHref("https://example.com"), true);
    assert.equal(isExternalHref("HTTP://example.com"), true);
    assert.equal(isExternalHref("mailto:a@b.c"), false);
    assert.equal(isExternalHref("/pricing"), false);
  });
});

describe("linkTarget", () => {
  test("a citation opens the source", () => {
    assert.deepEqual(linkTarget("cite:3"), { kind: "citation", n: 3 });
  });

  test("a file ref («من مستنداتك») routes to the host's chip, never the browser", () => {
    assert.deepEqual(linkTarget("fileref:F3.S7"), { kind: "fileRef", ref: "F3.S7" });
    assert.deepEqual(linkTarget("fileref:F2"), { kind: "fileRef", ref: "F2" });
    assert.deepEqual(linkTarget("fileref:F0"), { kind: "none" });
    assert.deepEqual(linkTarget("fileref:https://x.y"), { kind: "none" });
  });

  test("the web checkout never becomes a browser link (P6)", () => {
    assert.deepEqual(linkTarget("https://rayhanai.com/pricing"), { kind: "checkout" });
    assert.deepEqual(linkTarget("http://www.rayhanai.com/pricing"), { kind: "checkout" });
    assert.deepEqual(linkTarget(" https://rayhanai.com/pay/pro?x=1 "), { kind: "checkout" });
  });

  test("terms pages and other http(s) pages open in the browser, trimmed", () => {
    assert.deepEqual(linkTarget("https://rayhanai.com/promo-terms"), {
      kind: "external",
      url: "https://rayhanai.com/promo-terms",
    });
    assert.deepEqual(linkTarget("https://rayhanai.com/terms"), { kind: "external", url: "https://rayhanai.com/terms" });
    assert.deepEqual(linkTarget("https://rayhanai.com/privacy"), { kind: "external", url: "https://rayhanai.com/privacy" });
    assert.deepEqual(linkTarget(" https://example.com/a "), { kind: "external", url: "https://example.com/a" });
  });

  test("any other scheme or a relative path is no link", () => {
    assert.deepEqual(linkTarget("javascript:alert(1)"), { kind: "none" });
    assert.deepEqual(linkTarget("/pricing"), { kind: "none" });
    assert.deepEqual(linkTarget("tel:123"), { kind: "none" });
  });
});
