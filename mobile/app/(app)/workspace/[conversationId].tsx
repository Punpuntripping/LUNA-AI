import { Redirect, useLocalSearchParams } from "expo-router";

import { workspaceOpenParams } from "@/components/workspace/hrefs";
import { WorkspaceScreen } from "@/components/workspace/WorkspaceScreen";

/** `/workspace/{conversationId}` — «مساحة العمل» of a conversation (plan 05 §W1).
 *  `?tab=files[&view=angles][&item=<id>]` opens it on «الملفات» (`workspaceHref`). */
export default function WorkspaceRoute() {
  const { conversationId, ...params } = useLocalSearchParams<{
    conversationId: string;
    tab?: string;
    view?: string;
    item?: string;
  }>();
  if (typeof conversationId !== "string" || !conversationId) return <Redirect href="/" />;
  return <WorkspaceScreen key={conversationId} conversationId={conversationId} open={workspaceOpenParams(params)} />;
}
