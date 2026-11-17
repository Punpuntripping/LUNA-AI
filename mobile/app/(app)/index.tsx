import { Redirect } from "expo-router";

// The app opens on «محادثة جديدة». The conversation list that used to live here
// is now the sidebar («☰» in the chat header — src/components/sidebar).
export default function Home() {
  return <Redirect href="/c/new" />;
}
