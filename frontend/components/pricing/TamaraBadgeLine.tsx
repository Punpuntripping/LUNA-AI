import Image from "next/image";
import { cn } from "@/lib/utils";

/**
 * Tamara's official Arabic badge + a short line — the ONE Tamara mark Rayhan
 * draws itself (`.claude/plans/tamara_bnpl.md`):
 *   - "md": /pay's Tamara box, «[badge] دفعات شهرية. متوافقة مع الشريعة
 *     الإسلامية.», the fallback until Tamara's official widget paints (and for
 *     good if it never does) — `TamaraOption`;
 *   - "sm": each YEARLY card on /pricing, under «اشترك الآن», small:
 *     «قسمها على دفعات مع [badge]» (owner 2026-12-17, wording and placement
 *     his). Static: Tamara is sold on yearly plans only, to everyone once
 *     TAMARA_USERS is empty.
 *
 * Badge: brand assets v2, unaltered, aspect kept (KSA widget guidelines
 * §1.5.1) — 32px high at the payment option, 20px on a card.
 * `unoptimized`: outside public/brand/ the origin lock refuses the optimizer's
 * header-less internal fetch (400) — see the note on the matcher in
 * middleware.ts. The file is already 296×96.
 */
export function TamaraBadgeLine({
  size = "md",
  className,
}: {
  size?: "sm" | "md";
  className?: string;
}) {
  if (size === "sm") {
    // RTL: the words first (right), the badge ends the sentence (left).
    return (
      <div className={cn("flex items-center gap-1.5", className)}>
        <p className="text-xs text-muted-foreground">قسمها على دفعات مع</p>
        <Image
          src="/payments/tamara-badge-ar.png"
          alt="تمارا"
          width={62}
          height={20}
          unoptimized
          className="h-5 w-auto shrink-0"
        />
      </div>
    );
  }
  return (
    <div className={cn("flex items-center gap-3", className)}>
      <Image
        src="/payments/tamara-badge-ar.png"
        alt="تمارا"
        width={99}
        height={32}
        unoptimized
        className="h-8 w-auto shrink-0"
      />
      <p className="text-sm font-medium text-foreground">
        دفعات شهرية. متوافقة مع الشريعة الإسلامية.
      </p>
    </div>
  );
}
