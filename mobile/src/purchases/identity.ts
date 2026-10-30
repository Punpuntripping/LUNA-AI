import type { User } from "@contracts";

/** The RevenueCat app user id for a `/auth/me` user: the opaque
 *  `purchases_user_id`, or null (purchases stay off). Never `user_id`, never
 *  the email — security review 2026-10-28 M1. Pure: unit-tested under node. */
export function purchasesIdentity(user: Pick<User, "purchases_user_id"> | null | undefined): string | null {
  const id = user?.purchases_user_id;
  return typeof id === "string" && id.trim() !== "" ? id.trim() : null;
}
