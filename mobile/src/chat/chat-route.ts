// One chat screen, two addresses. `c/new` and `c/{id}` are the SAME route
// (`app/(app)/c/[id].tsx`, `id === "new"`), so the first send on a new chat
// (or a file / blog added there) creates the conversation and only moves the
// address to `c/{id}`: the mounted ChatScreen stays — no screen transition, no
// remount, the bubble and the answer appear where the user is (web: /chat →
// /chat/{id} swaps the page under the same layout). The address moves with
// setParams, so no history entry is added: back never returns to an empty
// duplicate of the new chat.
//
// Any OTHER change of `id` on a mounted route (a deep link handled in place —
// React Navigation's NAVIGATE to the focused route name updates its params) is
// a different conversation: a new screen state, i.e. a remount. Pure — no
// React / React Native imports (unit-tested).

export const NEW_CHAT_ROUTE_ID = "new";

/** `c/[id]` param → the conversation it shows (`null` = a new chat). */
export function conversationIdFromRoute(routeId: string): string | null {
  return routeId === NEW_CHAT_ROUTE_ID ? null : routeId;
}

/** The `c/[id]` param for a conversation (`null` = a new chat). */
export function routeIdFor(conversationId: string | null): string {
  return conversationId ?? NEW_CHAT_ROUTE_ID;
}

/** Which ChatScreen state a mounted `c/[id]` route shows (its React key). */
export interface ChatScreenIdentity {
  routeId: string;
  generation: number;
}

export function initialChatScreenIdentity(routeId: string): ChatScreenIdentity {
  return { routeId, generation: 0 };
}

/**
 * The identity after the route's `id` param became `routeId`. A move the
 * screen itself announced (`allowedInPlace`) keeps the same screen; anything
 * else is a new one. Unchanged input returns `prev` itself.
 */
export function nextChatScreenIdentity(
  prev: ChatScreenIdentity,
  routeId: string,
  allowedInPlace: (routeId: string) => boolean,
): ChatScreenIdentity {
  if (routeId === prev.routeId) return prev;
  return { routeId, generation: allowedInPlace(routeId) ? prev.generation : prev.generation + 1 };
}

export function chatScreenKey(identity: ChatScreenIdentity): string {
  return `chat-${identity.generation}`;
}

/** The addresses one mounted chat route moved itself to (one per route instance). */
export interface InPlaceMoves {
  allow(routeId: string): void;
  has(routeId: string): boolean;
}

export function createInPlaceMoves(): InPlaceMoves {
  const allowed = new Set<string>();
  return {
    allow: (routeId) => {
      allowed.add(routeId);
    },
    has: (routeId) => allowed.has(routeId),
  };
}
