import assert from "node:assert/strict";
import { test } from "node:test";

import {
  TAMARA_WIDGET_SCRIPT,
  tamaraWidgetAmount,
  tamaraWidgetScript,
  usableTamaraWidget,
} from "../tamara-widget";

test("the script follows the key's environment", () => {
  assert.equal(tamaraWidgetScript(true), TAMARA_WIDGET_SCRIPT.sandbox);
  assert.equal(tamaraWidgetScript(false), TAMARA_WIDGET_SCRIPT.live);
  assert.ok(TAMARA_WIDGET_SCRIPT.sandbox.startsWith("https://cdn-sandbox.tamara.co/"));
  assert.ok(TAMARA_WIDGET_SCRIPT.live.startsWith("https://cdn.tamara.co/"));
});

test("the amount is the yearly price in DDDD.dd", () => {
  assert.equal(tamaraWidgetAmount(79090), "790.90");
  assert.equal(tamaraWidgetAmount(99090), "990.90");
  assert.equal(tamaraWidgetAmount(100000), "1000.00");
  assert.equal(tamaraWidgetAmount(0), null);
  assert.equal(tamaraWidgetAmount(-5), null);
  assert.equal(tamaraWidgetAmount(12.5), null);
  assert.equal(tamaraWidgetAmount(null), null);
  assert.equal(tamaraWidgetAmount(undefined), null);
});

test("no usable key = no widget (the box keeps its own text)", () => {
  assert.equal(usableTamaraWidget(null), null);
  assert.equal(usableTamaraWidget(undefined), null);
  assert.equal(usableTamaraWidget({ public_key: "  ", sandbox: true }), null);
  assert.deepEqual(usableTamaraWidget({ public_key: " pk ", sandbox: true }), {
    public_key: "pk",
    sandbox: true,
  });
  // Anything but a literal true is live — never load the sandbox script by accident.
  assert.deepEqual(
    usableTamaraWidget({ public_key: "pk", sandbox: "yes" as unknown as boolean }),
    { public_key: "pk", sandbox: false },
  );
});
