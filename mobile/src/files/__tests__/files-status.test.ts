/// <reference types="node" />
import assert from "node:assert/strict";
import { describe, test } from "node:test";

import { ApiError, errorFromBody } from "@/api/errors";

import { angleMapHref, filesHref, libraryFileHref } from "../hrefs";
import { fileKeys, workspaceItemFileRefKeys } from "../keys";
import {
  FILES_STATUS_OFF,
  isFeatureOffError,
  isFileRefGone,
  noRetryOn,
  readFilesStatus,
  statusAfterAngleMapsOff,
  statusAfterFilesOff,
} from "../status";

// The rules behind useFilesStatus / the FEATURE_OFF guards / the file-ref
// retries — ports of frontend/hooks/use-files.ts and use-workspace-item-file-refs.ts.

const featureOff = errorFromBody(404, { error: { code: "FEATURE_OFF", message: "غير متاح" } }, null);
const http = (status: number) => new ApiError({ kind: "http", status, message: "تعذّر" });

describe("readFilesStatus", () => {
  test("only an explicit true turns «الملفات» on; loading / error / anything else is off", () => {
    assert.deepEqual(readFilesStatus(undefined, false), { enabled: false, settled: false, angleMaps: false, pinnedTexts: false });
    assert.deepEqual(readFilesStatus(undefined, true), { enabled: false, settled: true, angleMaps: false, pinnedTexts: false });
    assert.equal(readFilesStatus({ enabled: "yes" as unknown as boolean }, true).enabled, false);
    assert.deepEqual(readFilesStatus({ enabled: true }, true), { enabled: true, settled: true, angleMaps: false, pinnedTexts: false });
  });

  test("«الخيوط» and «الإحالات» never show without «الملفات» (an older backend omits them: off)", () => {
    assert.deepEqual(readFilesStatus({ enabled: true, angle_maps: true, pinned_texts: true }, true), {
      enabled: true,
      settled: true,
      angleMaps: true,
      pinnedTexts: true,
    });
    const off = readFilesStatus({ enabled: false, angle_maps: true, pinned_texts: true }, true);
    assert.equal(off.angleMaps, false);
    assert.equal(off.pinnedTexts, false);
  });

  test("signed out: everything off and settled (no request is made)", () => {
    assert.deepEqual(FILES_STATUS_OFF, { enabled: false, settled: true, angleMaps: false, pinnedTexts: false });
  });
});

describe("FEATURE_OFF", () => {
  test("recognised from the envelope only", () => {
    assert.equal(isFeatureOffError(featureOff), true);
    assert.equal(isFeatureOffError(http(404)), false, "a plain 404 is not the switch");
    assert.equal(isFeatureOffError(new Error("FEATURE_OFF")), false);
  });

  test("a /files call turns all of «الملفات» off; an angle-map call only «الخيوط»", () => {
    assert.deepEqual(statusAfterFilesOff(), { enabled: false });
    assert.deepEqual(statusAfterAngleMapsOff({ enabled: true, angle_maps: true, pinned_texts: true }), {
      enabled: true,
      angle_maps: false,
      pinned_texts: true,
    });
    assert.equal(statusAfterAngleMapsOff(undefined), undefined, "nothing cached: nothing to flip");
  });
});

describe("file refs", () => {
  test("403 / 404 / 410 are answers — never retried; others at most twice", () => {
    const retry = noRetryOn([403, 404, 410]);
    assert.equal(retry(0, http(404)), false);
    assert.equal(retry(0, http(410)), false);
    assert.equal(retry(0, http(403)), false);
    assert.equal(retry(0, http(500)), true);
    assert.equal(retry(1, http(500)), true);
    assert.equal(retry(2, http(500)), false);
    assert.equal(retry(0, new ApiError({ kind: "network", status: 0, message: "تعذّر" })), true);
  });

  test("410 = the attachment was deleted on purpose", () => {
    assert.equal(isFileRefGone(http(410)), true);
    assert.equal(isFileRefGone(http(404)), false);
    assert.equal(isFileRefGone(null), false);
  });
});

describe("keys + hrefs (web shapes)", () => {
  test("query keys match the web's", () => {
    assert.deepEqual(fileKeys.status("u1"), ["files", "status", "u1"]);
    assert.deepEqual(fileKeys.list(), ["files", "list"]);
    assert.deepEqual(fileKeys.detail("i1"), ["files", "detail", "i1"]);
    assert.deepEqual(fileKeys.angleMapList(), ["files", "angle-maps", "all"]);
    assert.deepEqual(fileKeys.angleMapList("c1"), ["files", "angle-maps", "c1"]);
    assert.deepEqual(fileKeys.angleMap("m1"), ["files", "angle-map", "m1"]);
    assert.deepEqual(workspaceItemFileRefKeys.byItem("w1"), ["workspace-item-file-refs", "w1"]);
    assert.deepEqual(workspaceItemFileRefKeys.section("w1", "F3.S7"), ["workspace-item-file-refs", "w1", "section", "F3.S7"]);
  });

  test("routes are encoded", () => {
    assert.equal(filesHref(), "/files");
    assert.equal(libraryFileHref("a/b"), "/files/a%2Fb");
    assert.equal(angleMapHref("m 1"), "/files/angles/m%201");
  });
});
