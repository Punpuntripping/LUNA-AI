import Image from "next/image";
import { cn } from "@/lib/utils";

/**
 * The «ريحان» lockup — Kufic wordmark with the leaf over the ن — theme-swapped.
 *
 * ONE component for every chrome surface (site header, mobile nav, footer,
 * sidebar, login, the empty-chat hero, the landing comparison) because the
 * swap is two `<Image>`s and a `dark:` pair, and hand-rolled copies of that are
 * chances to ship a logo that is invisible in one theme.
 *
 * Masters live in `public/brand/` (`rayhan-logo-light.png` green on cream,
 * `rayhan-logo-dark.png` cream on green, both with the ground baked in). The
 * two files used here are cut from them onto transparency, trimmed, 640px wide:
 *   - `lockup-on-light.png` — deep green `#264236` ink. Shown in light mode.
 *   - `lockup-on-dark.png`  — cream `#FCF8F2` ink. Shown in dark mode.
 * Same artwork, same crop box (640×326), only the ink differs. The leaf's vein
 * is a cut in the shape, so it shows whatever surface sits behind.
 *
 * Sized by HEIGHT with `w-auto` — pass the height through `className`. The
 * lockup is ~2:1, so `h-7` is ~55px wide.
 *
 * The lockup CONTAINS the wordmark, so never pair it with a «ريحان» text label:
 * that renders the brand name twice. `alt` carries the name for screen readers
 * and for the case where neither image loads.
 *
 * `dark:` is a CSS variant, so no client JS is involved in the swap
 * (next-themes writes `class` on <html>; see `providers.tsx`).
 */
export function BrandLockup({
  className,
  priority = false,
}: {
  /** Height utility, e.g. `h-10`. Width follows from the aspect ratio. */
  className?: string;
  /** Set on above-the-fold surfaces (the site header) to skip lazy loading. */
  priority?: boolean;
}) {
  return (
    <>
      <Image
        src="/brand/lockup-on-light.png"
        alt="ريحان"
        width={640}
        height={326}
        priority={priority}
        className={cn("w-auto dark:hidden", className)}
      />
      <Image
        src="/brand/lockup-on-dark.png"
        alt="ريحان"
        width={640}
        height={326}
        priority={priority}
        className={cn("hidden w-auto dark:block", className)}
      />
    </>
  );
}
