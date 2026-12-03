/// <reference types="node" />
import assert from "node:assert/strict";
import { describe, test } from "node:test";

import {
  chatScreenKey,
  conversationIdFromRoute,
  createInPlaceMoves,
  initialChatScreenIdentity,
  NEW_CHAT_ROUTE_ID,
  nextChatScreenIdentity,
  routeIdFor,
  type ChatScreenIdentity,
} from "../chat-route";

const X = "3f2b6c1e-0000-4000-8000-000000000001";
const Y = "3f2b6c1e-0000-4000-8000-000000000002";

/** The route's render loop: each param value in turn → the key it renders. */
function keysFor(routeIds: string[], moves = createInPlaceMoves()): string[] {
  let identity: ChatScreenIdentity = initialChatScreenIdentity(routeIds[0]);
  return routeIds.map((routeId) => {
    identity = nextChatScreenIdentity(identity, routeId, moves.has);
    return chatScreenKey(identity);
  });
}

describe("chat route ids", () => {
  test("«new» is the new chat, anything else a conversation", () => {
    assert.equal(conversationIdFromRoute(NEW_CHAT_ROUTE_ID), null);
    assert.equal(conversationIdFromRoute(X), X);
    assert.equal(routeIdFor(null), NEW_CHAT_ROUTE_ID);
    assert.equal(routeIdFor(X), X);
  });
});

describe("nextChatScreenIdentity — the first send stays on the same screen", () => {
  test("new → the conversation the screen created: same key (no remount)", () => {
    const moves = createInPlaceMoves();
    moves.allow(X);
    const [first, second] = keysFor([NEW_CHAT_ROUTE_ID, X], moves);
    assert.equal(first, second);
  });

  test("a refused first send moves back to new on the same screen", () => {
    const moves = createInPlaceMoves();
    moves.allow(X);
    moves.allow(NEW_CHAT_ROUTE_ID);
    const keys = keysFor([NEW_CHAT_ROUTE_ID, X, NEW_CHAT_ROUTE_ID], moves);
    assert.equal(new Set(keys).size, 1);
  });

  test("an id the screen did not move to (a deep link handled in place) remounts", () => {
    const moves = createInPlaceMoves();
    moves.allow(X);
    const [onNew, onX, onY] = keysFor([NEW_CHAT_ROUTE_ID, X, Y], moves);
    assert.equal(onNew, onX);
    assert.notEqual(onX, onY);
  });

  test("no announced move: every change of id is a new screen state", () => {
    const keys = keysFor([X, Y, X, NEW_CHAT_ROUTE_ID]);
    assert.equal(new Set(keys).size, 4);
  });

  test("an unchanged param returns the same identity object (no state update)", () => {
    const identity = initialChatScreenIdentity(X);
    assert.equal(nextChatScreenIdentity(identity, X, () => false), identity);
  });

  test("moves are per route instance", () => {
    const mine = createInPlaceMoves();
    const other = createInPlaceMoves();
    mine.allow(X);
    assert.equal(mine.has(X), true);
    assert.equal(other.has(X), false);
  });
});
