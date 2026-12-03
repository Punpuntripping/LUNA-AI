/// <reference types="node" />
import assert from "node:assert/strict";
import { describe, test } from "node:test";

import {
  collectionView,
  nextEverHadItems,
  searchTerm,
  SEARCH_COPY,
  showMinLengthHint,
  showSearchBox,
} from "../search-model";

// The قوالبي / مدوناتي search box — ports of the web's useSearchQuery
// (frontend/hooks/use-search.ts) and the grids' latch + state order.

describe("searchTerm (the 3-character floor)", () => {
  test("below the floor nothing is sent", () => {
    assert.equal(searchTerm(""), "");
    assert.equal(searchTerm("عق"), "");
    assert.equal(searchTerm("  عق  "), "");
  });

  test("at or past the floor: trimmed", () => {
    assert.equal(searchTerm(" عقد "), "عقد");
    assert.equal(searchTerm("فسخ العقد"), "فسخ العقد");
  });
});

describe("showMinLengthHint", () => {
  test("only for 1–2 characters", () => {
    assert.equal(showMinLengthHint(""), false);
    assert.equal(showMinLengthHint("ع"), true);
    assert.equal(showMinLengthHint("عق"), true);
    assert.equal(showMinLengthHint("عقد"), false);
    assert.equal(SEARCH_COPY.minLengthHint, "اكتب 3 أحرف على الأقل للبحث");
  });
});

describe("the box's latch", () => {
  test("appears with the first non-empty list, then stays", () => {
    let had = false;
    had = nextEverHadItems(had, 0);
    assert.equal(showSearchBox(had, false), false);
    had = nextEverHadItems(had, 4);
    assert.equal(showSearchBox(had, false), true);
    // A no-match search: the filtered list is empty, the box stays.
    had = nextEverHadItems(had, 0);
    assert.equal(showSearchBox(had, true), true);
    assert.equal(showSearchBox(had, false), true);
  });

  test("an empty collection never shows a box unless a search is live", () => {
    assert.equal(showSearchBox(false, true), true);
  });
});

describe("collectionView (web order)", () => {
  const base = { isLoading: false, isError: false, count: 0, isSearching: false };
  test("loading → error → search-empty → empty → list", () => {
    assert.equal(collectionView({ ...base, isLoading: true, isError: true }), "loading");
    assert.equal(collectionView({ ...base, isError: true, count: 3 }), "error");
    assert.equal(collectionView({ ...base, isSearching: true }), "search-empty");
    assert.equal(collectionView(base), "empty");
    assert.equal(collectionView({ ...base, count: 2, isSearching: true }), "list");
  });
});
