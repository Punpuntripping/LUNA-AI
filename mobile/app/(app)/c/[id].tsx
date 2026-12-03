import { Redirect, useLocalSearchParams, useNavigation, type NativeStackNavigationProp } from "expo-router";
import { useCallback, useState } from "react";

import {
  chatScreenKey,
  conversationIdFromRoute,
  createInPlaceMoves,
  initialChatScreenIdentity,
  nextChatScreenIdentity,
  routeIdFor,
} from "@/chat/chat-route";
import { ChatScreen } from "@/components/chat/ChatScreen";

type ChatRouteParams = { "c/[id]": { id: string } };

// The chat: `c/new` («محادثة جديدة» — nothing exists server-side until the
// first send) and a conversation `c/{id}` (deep-linkable: rayhan://c/{id} —
// push taps land here). One route for both, so the new chat's first send only
// moves the address to `c/{id}` and the screen stays mounted (chat/chat-route.ts).
export default function ConversationScreen() {
  const { id } = useLocalSearchParams<{ id: string }>();
  const routeId = typeof id === "string" ? id : "";
  const navigation = useNavigation<NativeStackNavigationProp<ChatRouteParams, "c/[id]">>();

  // Key: a different conversation is a new screen state (composer draft,
  // scroll, sheets) — except a move the screen announced itself.
  const [moves] = useState(createInPlaceMoves);
  const [identity, setIdentity] = useState(() => initialChatScreenIdentity(routeId));
  const next = nextChatScreenIdentity(identity, routeId, moves.has);
  if (next !== identity) setIdentity(next);

  // setParams on THIS route (not the focused one): no history entry, no transition.
  const moveTo = useCallback(
    (conversationId: string | null) => {
      const target = routeIdFor(conversationId);
      moves.allow(target);
      navigation.setParams({ id: target });
    },
    [moves, navigation],
  );

  if (!routeId) return <Redirect href="/" />;
  return <ChatScreen key={chatScreenKey(next)} conversationId={conversationIdFromRoute(routeId)} onMoveTo={moveTo} />;
}
