import { Redirect, useLocalSearchParams } from "expo-router";

import { TemplateEditorScreen } from "@/components/templates/TemplateEditorScreen";

/** `/templates/{id}` — one قالب in the editor (web app/templates/[id]/page.tsx). */
export default function TemplateRoute() {
  const { id } = useLocalSearchParams<{ id: string }>();
  if (typeof id !== "string" || !id) return <Redirect href="/" />;
  return <TemplateEditorScreen key={id} templateId={id} />;
}
