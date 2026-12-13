"use client";

import { useState } from "react";
import Image from "next/image";
import { AlertTriangle, Loader2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { TamaraWidget } from "@/components/pricing/TamaraWidget";
import { useTamaraCheckout } from "@/hooks/use-payments";
import {
  tamaraWidgetAmount,
  usableTamaraWidget,
  type TamaraWidgetConfig,
} from "@/lib/tamara-widget";

/** Only ever send the browser to Tamara's own checkout host. */
function isTamaraCheckoutUrl(raw: string): boolean {
  try {
    const url = new URL(raw);
    return (
      url.protocol === "https:" &&
      (url.hostname === "tamara.co" || url.hostname.endsWith(".tamara.co"))
    );
  } catch {
    return false;
  }
}

/** Arabic-Indic → Latin digits, spaces / dashes / brackets / + dropped. */
function digitsOf(raw: string): string {
  return (
    raw
      // A parser that must ACCEPT Arabic-Indic input (a phone typed on an
      // Arabic keyboard) — nothing here is rendered.
      // eslint-disable-next-line no-restricted-syntax
      .replace(/[٠-٩]/g, (d) => String("٠١٢٣٤٥٦٧٨٩".indexOf(d)))
      .replace(/[\s\-()+]/g, "")
  );
}

/** A Saudi mobile as typed: 05XXXXXXXX (Arabic-Indic digits allowed). The
 *  server re-checks and normalizes; this only spares a round trip. */
function looksLikeSaudiMobile(raw: string): boolean {
  return /^(?:00966|966|0)?5\d{8}$/.test(digitsOf(raw));
}

/** The same number however it was typed (05…, 5…, +966…) → one key. */
function phoneKey(raw: string): string {
  return digitsOf(raw).replace(/^(?:00966|966|0)/, "");
}

/** The box's own Tamara line — the fallback for Tamara's official widget. */
function OwnTamaraLine() {
  return (
    <div className="flex items-center gap-3">
      {/* Tamara's official Arabic badge, 32px high, unaltered (KSA widget
          guidelines §1.5.1 — brand assets v2). */}
      {/* `unoptimized`: outside public/brand/ the origin lock refuses the
          optimizer's header-less internal fetch (400) — see the note on
          the matcher in middleware.ts. The file is already 296×96. */}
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

/**
 * «ادفع على دفعات مع تمارا» — under the card form on a YEARLY checkout only
 * (247, .claude/plans/tamara_bnpl.md). Rendered only when the server's
 * checkout said `tamara_available`.
 *
 * Opening Tamara prices the SAME yearly sale again on the server (the card
 * quote above stops being the open one — money that still lands on it is
 * honoured, so the card form keeps working if Tamara says no). The phone goes
 * to Tamara only; Rayhan does not store it.
 */
export function TamaraOption({
  planId,
  offer,
  amountHalalas,
  widget,
}: {
  planId: string;
  offer: string | null;
  /** The yearly price this checkout charges — what the widget splits. */
  amountHalalas: number;
  /** Tamara's official widget (server `tamara_widget`); null = own text. */
  widget: TamaraWidgetConfig | null;
}) {
  const widgetConfig = usableTamaraWidget(widget);
  const widgetAmount = tamaraWidgetAmount(amountHalalas);
  const [phone, setPhone] = useState("");
  const [localError, setLocalError] = useState<string | null>(null);
  // Tamara's pre-check said no for this number: the button stays greyed out
  // until the number changes (go-live checklist — "greyed-out for ineligible
  // customers"). The card form above is untouched.
  const [ineligiblePhone, setIneligiblePhone] = useState<string | null>(null);
  const tamara = useTamaraCheckout();
  const ineligible = ineligiblePhone !== null && ineligiblePhone === phoneKey(phone);

  const submit = () => {
    if (ineligible) return;
    setLocalError(null);
    if (!looksLikeSaudiMobile(phone)) {
      setLocalError("أدخل رقم جوال سعودي صحيح يبدأ بـ 05");
      return;
    }
    const isMobile =
      typeof window !== "undefined" &&
      window.matchMedia?.("(max-width: 768px)").matches;
    tamara.mutate(
      { planId, phone: phone.trim(), offer, isMobile },
      {
        onSuccess: (res) => {
          if (!isTamaraCheckoutUrl(res.checkout_url)) {
            setLocalError("تعذّر فتح صفحة تمارا الآن، حاول مجدداً أو ادفع بالبطاقة");
            return;
          }
          window.location.assign(res.checkout_url);
        },
        onError: (err) => {
          if (err.code === "PAYMENT_TAMARA_NOT_ELIGIBLE") setIneligiblePhone(phoneKey(phone));
        },
      },
    );
  };

  // Still "pending" after success while the browser navigates away.
  const busy = tamara.isPending || tamara.isSuccess;
  const error = ineligible
    ? null
    : localError ||
      (tamara.isError && tamara.error?.code !== "PAYMENT_TAMARA_NOT_ELIGIBLE"
        ? tamara.error?.message || "تعذّر فتح صفحة تمارا الآن، حاول مجدداً أو ادفع بالبطاقة"
        : null);

  return (
    <section
      className="flex flex-col gap-3 rounded-2xl border border-border bg-card p-5"
      data-testid="tamara-option"
    >
      <div className="flex flex-col gap-1.5">
        <h2 className="text-base font-bold text-foreground">
          أو قسّم المبلغ على دفعات مع تمارا
        </h2>
        {/* Tamara's official widget (logo + Tamara's copy + its popup — the
            KSA widget guidelines); our own badge + line until it paints, and
            for good if it never does (no key, script blocked, Tamara down). */}
        {widgetConfig && widgetAmount ? (
          <TamaraWidget config={widgetConfig} amount={widgetAmount} fallback={<OwnTamaraLine />} />
        ) : (
          <OwnTamaraLine />
        )}
        <p className="text-sm leading-relaxed text-muted-foreground">
          تختار خطة الدفع وتكمل العملية في صفحة تمارا، ثم تعود إلى ريحان ويُفعَّل
          اشتراكك السنوي فور اعتماد الطلب. هذا الاشتراك لا يتجدد تلقائياً.
        </p>
      </div>

      <div className="flex flex-col gap-2">
        <label htmlFor="tamara-phone" className="text-sm font-medium text-foreground">
          رقم جوالك
        </label>
        <input
          id="tamara-phone"
          type="tel"
          inputMode="tel"
          autoComplete="tel-national"
          value={phone}
          onChange={(e) => setPhone(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter") submit();
          }}
          placeholder="05XXXXXXXX"
          disabled={busy}
          className={`w-full rounded-md border bg-background px-3 py-2 text-sm text-foreground placeholder:text-muted-foreground focus:outline-none focus:ring-2 focus:ring-ring focus:border-transparent transition-colors ${
            error ? "border-destructive" : "border-input"
          }`}
          dir="ltr"
          data-testid="tamara-phone"
        />
        <p className="text-xs text-muted-foreground">
          يُرسَل إلى تمارا للتحقق منك فقط، ولا نحفظه لدينا.
        </p>
      </div>

      {ineligible && (
        <p className="text-sm text-muted-foreground" data-testid="tamara-ineligible">
          الدفع عبر تمارا غير متاح لهذا الرقم حالياً. يمكنك الدفع بالبطاقة أعلاه.
        </p>
      )}

      {error && (
        <p
          className="flex items-start gap-2 text-sm text-destructive"
          data-testid="tamara-error"
        >
          <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" />
          <span>{error}</span>
        </p>
      )}

      <Button
        variant="outline"
        className="w-full"
        onClick={submit}
        disabled={busy || ineligible}
        data-testid="tamara-submit"
      >
        {busy ? (
          <>
            <Loader2 className="h-4 w-4 animate-spin" />
            جارٍ فتح صفحة تمارا…
          </>
        ) : (
          "الدفع بالتقسيط عبر تمارا"
        )}
      </Button>
    </section>
  );
}
