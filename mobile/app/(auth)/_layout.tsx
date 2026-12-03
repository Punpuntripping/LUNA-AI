import { Stack } from "expo-router";

import { useTheme } from "@/theme/ThemeProvider";

// Login (the email-code screen) is always the bottom of this stack: the guard,
// a forced sign-out and every «back» land on it. login-password is pushed on top.
export const unstable_settings = { anchor: "login" };

// Reached only while signed out — the root Stack.Protected guard swaps this
// group for (app) the moment a session is established.
export default function AuthLayout() {
  const { colours } = useTheme();
  return (
    <Stack screenOptions={{ headerShown: false, contentStyle: { backgroundColor: colours.canvas } }}>
      <Stack.Screen name="login" />
      <Stack.Screen name="login-password" />
      <Stack.Screen name="signup" />
      <Stack.Screen name="verify-email" />
      <Stack.Screen name="forgot-password" />
      <Stack.Screen name="reset-password" />
    </Stack>
  );
}
