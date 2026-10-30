import { useQuery } from "@tanstack/react-query";

import { getSubscription } from "@/api/payments";

/** `GET /payments/subscription`. Shared key: whatever changes the plan (a
 *  purchase, a restore) invalidates it and the settings screen follows. */
export const subscriptionKeys = {
  all: ["payments", "subscription"] as const,
};

/** Always fresh on open and on the app's return to the foreground (back from
 *  the store's subscription screen). */
export function useSubscription() {
  return useQuery({ queryKey: subscriptionKeys.all, queryFn: getSubscription, staleTime: 0 });
}
