import { cn } from "@/lib/utils";

interface DownloadQrTileProps {
  /** Rendered QR edge in px (the white tile adds its padding around it). */
  size?: number;
  className?: string;
}

/**
 * The QR for `https://rayhanai.com/download` (the smart link: App Store on an
 * iPhone, Google Play on Android) with its caption.
 *
 * The SVG is dark modules on a TRANSPARENT background, so it always sits on a
 * WHITE tile — in dark mode a bare QR would be dark-on-dark and unscannable.
 * No hooks, no handlers: usable from server and client components alike.
 */
export function DownloadQrTile({ size = 128, className }: DownloadQrTileProps) {
  return (
    <figure className={cn("flex flex-col items-center gap-2", className)}>
      <div className="rounded-lg bg-white p-2 shadow-sm ring-1 ring-black/5">
        {/* eslint-disable-next-line @next/next/no-img-element */}
        <img
          src="/brand/stores/download-qr.svg"
          alt="رمز QR لتحميل تطبيق ريحان"
          width={size}
          height={size}
          style={{ width: size, height: size }}
          className="block"
        />
      </div>
      <figcaption className="text-center text-xs text-muted-foreground">
        امسح الرمز بكاميرا جوالك
      </figcaption>
    </figure>
  );
}
