import { Redirect, useLocalSearchParams } from "expo-router";

import { BlogPostScreen } from "@/components/blogs/BlogPostScreen";

/** `/blogs/{token}` — one post of مدوناتي (web app/blogs/[token]/page.tsx). */
export default function BlogPostRoute() {
  const { token } = useLocalSearchParams<{ token: string }>();
  if (typeof token !== "string" || !token) return <Redirect href="/" />;
  return <BlogPostScreen key={token} token={token} />;
}
