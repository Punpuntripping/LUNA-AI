import { create } from "zustand";

// Is the purchases SDK usable on this install? False until `sdk.ts` has
// configured it: a build without the native module (every dev build before
// Phase 4b) or without a store API key stays false, and every buy entry point
// stays hidden. Entry points read `usePurchasesAvailable()`; only sdk.ts sets it.

interface AvailabilityState {
  available: boolean;
  setAvailable: (available: boolean) => void;
}

export const usePurchasesAvailability = create<AvailabilityState>((set) => ({
  available: false,
  setAvailable: (available) => set({ available }),
}));

export function usePurchasesAvailable(): boolean {
  return usePurchasesAvailability((s) => s.available);
}
