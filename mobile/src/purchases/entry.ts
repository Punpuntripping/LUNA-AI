import { useUpdateGate } from "@/stores/update-gate";

import { usePurchasesAvailability, usePurchasesAvailable } from "./availability";

// Every buy entry point (plan 08 §4: quota notice, parallel-limit notice,
// Basic-ended prompt, settings «ترقية الباقة», checkout links → paywall) shows
// only when the backend switched in-app purchases on (`/app/config`
// `iap_enabled === true`) AND the purchases SDK is configured on this install.
// Either one false → the app sells nothing, so this code ships dark over the air.

/** Hook form, for components. */
export function useIapEntryVisible(): boolean {
  const enabled = useUpdateGate((s) => s.iapEnabled);
  const available = usePurchasesAvailable();
  return enabled && available;
}

/** Imperative form, for async flows that must re-check at the moment they act. */
export function isIapEntryVisible(): boolean {
  return useUpdateGate.getState().iapEnabled && usePurchasesAvailability.getState().available;
}
