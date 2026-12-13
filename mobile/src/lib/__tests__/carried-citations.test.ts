/// <reference types="node" />
import assert from "node:assert/strict";
import { test } from "node:test";

import { carriedOriginByN, carriedOrigins } from "../carried-citations";

// «البحث التكميلي» — a completion report's carried source cites as the «WI-n»
// chip of the search it came from (supplementary_search.md D23, D25). Only a
// `ref_id` the completion both chose (`carried`) and put into the search
// (`injected`) counts; a card that is gone leaves the plain «[n]». The phone's
// copy of the web's carried-citations test.

const metadata = {
  confidence: "high",
  supplement: {
    chain: ["WI-2", "WI-1"],
    carried: [
      { ref_id: "reg:a", origin_item_id: "wi1", origin_sub_query_index: 4 },
      { ref_id: "reg:b", origin_item_id: "wi2", origin_sub_query_index: 3 },
      // Chosen, but the fresh search found it too: not injected, not carried.
      { ref_id: "reg:fresh", origin_item_id: "wi1", origin_sub_query_index: 0 },
      // Its card was deleted.
      { ref_id: "reg:gone", origin_item_id: "deleted", origin_sub_query_index: 0 },
    ],
    injected: ["reg:a", "reg:b", "reg:gone"],
  },
};

const seqs = new Map([
  ["wi1", 1],
  ["wi2", 2],
]);
const seqOf = (id: string) => seqs.get(id) ?? null;

test("carried ∩ injected only", () => {
  assert.deepEqual(
    [...carriedOrigins(metadata)],
    [
      ["reg:a", "wi1"],
      ["reg:b", "wi2"],
      ["reg:gone", "deleted"],
    ],
  );
});

test("n → the origin card's seq; fresh and gone sources stay [n]", () => {
  const references = [
    { n: 1, ref_id: "reg:fresh" },
    { n: 7, ref_id: "reg:a" },
    { n: 9, ref_id: "reg:b" },
    { n: 11, ref_id: "reg:gone" },
    { n: 12, ref_id: "reg:other" },
  ];
  assert.deepEqual(
    [...carriedOriginByN(metadata, references, seqOf)],
    [
      [7, 1],
      [9, 2],
    ],
  );
});

test("a recalled source is the new report's own [n]", () => {
  const md = {
    supplement: {
      carried: [
        { ref_id: "reg:asked", origin_item_id: "wi2", origin_sub_query_index: -1, recalled: true },
        { ref_id: "reg:a", origin_item_id: "wi1", origin_sub_query_index: 4 },
      ],
      recalled: ["WI-2·2"],
      injected: ["reg:asked", "reg:a"],
    },
  };
  const references = [
    { n: 3, ref_id: "reg:asked" },
    { n: 4, ref_id: "reg:a" },
  ];
  assert.deepEqual([...carriedOriginByN(md, references, seqOf)], [[4, 1]]);
});

test("an ordinary report, or malformed metadata, maps nothing", () => {
  const refs = [{ n: 1, ref_id: "reg:a" }];
  for (const md of [
    undefined,
    null,
    {},
    { supplement: null },
    { supplement: { carried: "x", injected: ["reg:a"] } },
    { supplement: { carried: [{ ref_id: "reg:a", origin_item_id: "wi1" }] } },
    { supplement: { carried: [{ ref_id: 5, origin_item_id: "wi1" }], injected: [5] } },
    [],
  ]) {
    assert.equal(carriedOriginByN(md, refs, seqOf).size, 0);
  }
});
