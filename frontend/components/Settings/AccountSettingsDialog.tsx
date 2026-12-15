"use client";

import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { CheckCircle2, Loader2 } from "lucide-react";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Button, buttonVariants } from "@/components/ui/button";
import { Separator } from "@/components/ui/separator";
import { Switch } from "@/components/ui/switch";
import { useMarketingEmail, useUpdateMarketingEmail } from "@/hooks/use-preferences";
import { cn } from "@/lib/utils";
import { PasswordCodeReset } from "@/components/auth/PasswordCodeReset";
import { ApiClientError } from "@/lib/api";
import { useAuthStore } from "@/stores/auth-store";
import { DeleteAccountDialog } from "@/components/Settings/DeleteAccountDialog";

interface AccountSettingsDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
}

/**
 * إعدادات الحساب — preferred name · password · marketing email · log out of all
 * devices · delete account.
 *
 * The subscription section (plan, «تغيير الباقة», «إلغاء الاشتراك», «ترقية
 * الباقة») and the stored card moved to «ترقية باقتك» (`SubscriptionDialog`)
 * when the settings menu was regrouped (owner 2026-12-15): one place manages
 * the subscription.
 *
 * Password: set AND change both go through the emailed code (owner decision
 * 2026-10-13 — email code only, no current-password form, same as the mobile
 * app): «إرسال رمز إلى بريدك» → code + new password → POST
 * /auth/password/reset → the returned session replaces the current one. The
 * web no longer calls /auth/change-password or /auth/set-password.
 *
 * `user.has_password` (migration 141, server-resolved — NOT the Supabase
 * session's `app_metadata.providers`, which stays ["google"] forever after a
 * Google account gains a password) now only picks the heading and copy:
 * «تعيين كلمة مرور» vs «تغيير كلمة المرور». The flow is identical either way.
 */
export function AccountSettingsDialog({
  open,
  onOpenChange,
}: AccountSettingsDialogProps) {
  const router = useRouter();
  const marketingEmail = useMarketingEmail(open);
  const updateMarketingEmail = useUpdateMarketingEmail();
  const logoutAll = useAuthStore((s) => s.logoutAll);
  const savePreferredName = useAuthStore((s) => s.savePreferredName);
  // `call_name` is the resolved answer (override → derived first name), which
  // is exactly what the field should show whether or not one was ever typed.
  const callName = useAuthStore((s) => s.user?.call_name);

  const [nameInput, setNameInput] = useState("");
  const [nameError, setNameError] = useState<string | null>(null);
  const [nameSaved, setNameSaved] = useState(false);
  const [isSavingName, setIsSavingName] = useState(false);

  // Server-resolved (/auth/me). Undefined on a degraded read → treated as
  // "no password" — copy only; the code flow is the same either way.
  const hasPassword = useAuthStore((s) => s.user?.has_password ?? false);
  // The code goes to the signed-in account's OWN address — never editable.
  const accountEmail = useAuthStore((s) => s.user?.email ?? "");

  // Bumped to remount <PasswordCodeReset> back at step 1 (dialog closed, or a
  // password just saved) — the form holds its own step / code / fields.
  const [passwordFormKey, setPasswordFormKey] = useState(0);
  // Which success line to show: "changed" vs "set" (first password).
  const [passwordSaved, setPasswordSaved] = useState<"changed" | "set" | null>(
    null,
  );

  const [confirmLogoutAll, setConfirmLogoutAll] = useState(false);
  const [logoutAllError, setLogoutAllError] = useState<string | null>(null);
  const [isLoggingOutAll, setIsLoggingOutAll] = useState(false);

  const [deleteOpen, setDeleteOpen] = useState(false);

  // Seed the field from the resolved name every time the dialog opens — and
  // again after a save, since the server may answer with something other than
  // what was typed (trimmed, or the derived default when the field was
  // cleared). `callName` only ever changes on save or on a /auth/me refresh,
  // so this never yanks the input out from under someone mid-type.
  useEffect(() => {
    if (!open) return;
    setNameInput(callName ?? "");
  }, [open, callName]);

  const resetPasswordForm = () => {
    setPasswordFormKey((k) => k + 1);
    setPasswordSaved(null);
  };

  const handleOpenChange = (next: boolean) => {
    if (!next) {
      resetPasswordForm();
      setNameError(null);
      setNameSaved(false);
      setLogoutAllError(null);
    }
    onOpenChange(next);
  };

  const handleSavePreferredName = async (e: React.FormEvent) => {
    e.preventDefault();
    setNameError(null);
    setNameSaved(false);
    setIsSavingName(true);
    try {
      // An emptied field is not an error — it clears the override, and the
      // server replies with the name derived from the registration name.
      await savePreferredName(nameInput.trim() || null);
      setNameSaved(true);
    } catch (err) {
      setNameError(
        err instanceof ApiClientError && err.message
          ? err.message
          : "تعذّر حفظ الاسم. حاول مجددًا.",
      );
    } finally {
      setIsSavingName(false);
    }
  };

  /** The session was already replaced by `resetPasswordWithCode` (and the user
   *  re-read from /auth/me, so `has_password` is now true). Reset the form to
   *  step 1 and say so inline — the app has no toast system.
   *
   *  `hasPassword` here is the value from the render that started the submit
   *  (the form calls the `onSuccess` it captured then), i.e. BEFORE the reset —
   *  exactly what decides «تعيين» vs «تغيير» for the line we show. */
  const handlePasswordSaved = () => {
    setPasswordSaved(hasPassword ? "changed" : "set");
    setPasswordFormKey((k) => k + 1);
  };

  const handleLogoutAll = async () => {
    setLogoutAllError(null);
    setIsLoggingOutAll(true);
    try {
      await logoutAll();
      router.push("/login");
    } catch {
      setLogoutAllError("تعذّر تسجيل الخروج من الأجهزة. حاول مجددًا.");
      setIsLoggingOutAll(false);
    }
  };

  return (
    <>
      <Dialog open={open} onOpenChange={handleOpenChange}>
        <DialogContent
          // Three stacked sections overflow a short viewport, and DialogContent
          // is centred with translate-y-[-50%] — without a bounded height the
          // overflow is simply unreachable. Same fix as OnboardingDialog.
          className="max-h-[85dvh] max-w-md overflow-y-auto"
          presentation="mobileSheet"
          dir="rtl"
          lang="ar"
          data-testid="account-settings-dialog"
        >
          <DialogHeader>
            <DialogTitle>إعدادات الحساب</DialogTitle>
            <DialogDescription>
              طريقة مناداتك وكلمة المرور والجلسات وحذف الحساب.
            </DialogDescription>
          </DialogHeader>

          <div className="flex flex-col gap-4">
            <form
              onSubmit={handleSavePreferredName}
              className="flex flex-col gap-3"
              noValidate
            >
              <h3 className="text-sm font-semibold text-foreground">
                بماذا تحب أن نناديك؟
              </h3>
              <p className="text-sm text-muted-foreground">
                الاسم الذي يستخدمه ريحان عند مخاطبتك. الافتراضي هو اسمك عند
                التسجيل.
              </p>

              <input
                id="preferred-name"
                type="text"
                value={nameInput}
                onChange={(e) => {
                  setNameInput(e.target.value);
                  setNameSaved(false);
                }}
                // Mirrors users.preferred_name VARCHAR(60); the server caps it
                // again on write — this is convenience, not the enforcement.
                maxLength={60}
                autoComplete="nickname"
                placeholder="مثال: أبو محمد"
                aria-label="بماذا تحب أن نناديك؟"
                data-testid="preferred-name-input"
                className="w-full rounded-md border border-input bg-background px-3 py-2 text-sm text-foreground transition-colors placeholder:text-muted-foreground focus:border-transparent focus:outline-none focus:ring-2 focus:ring-ring"
              />

              {nameError && (
                <p
                  className="text-sm text-destructive"
                  data-testid="preferred-name-error"
                >
                  {nameError}
                </p>
              )}

              {nameSaved && (
                <p
                  className="flex items-start gap-2 text-sm text-success-fg"
                  data-testid="preferred-name-success"
                >
                  <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0" />
                  تم الحفظ.
                </p>
              )}

              <Button
                type="submit"
                variant="outline"
                // Nothing to save when the field already matches the stored
                // answer — including the case where both are empty.
                disabled={isSavingName || nameInput.trim() === (callName ?? "")}
                className="w-full"
                data-testid="preferred-name-submit"
              >
                {isSavingName && <Loader2 className="h-4 w-4 animate-spin" />}
                {isSavingName ? "جارٍ الحفظ…" : "حفظ"}
              </Button>
            </form>

            <Separator />

            {accountEmail && (
              <>
                <div
                  className="flex flex-col gap-3"
                  data-testid="password-section"
                >
                  <h3 className="text-sm font-semibold text-foreground">
                    {hasPassword ? "تغيير كلمة المرور" : "تعيين كلمة مرور"}
                  </h3>
                  {!hasPassword && (
                    <p className="text-sm text-muted-foreground">
                      سجّلت الدخول عبر Google، فلا توجد كلمة مرور لحسابك. عيّن
                      كلمة مرور لتتمكّن من الدخول بالبريد الإلكتروني أيضًا.
                    </p>
                  )}

                  {passwordSaved && (
                    <p
                      className="flex items-start gap-2 text-sm text-success-fg"
                      role="status"
                      data-testid="change-password-success"
                    >
                      <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0" />
                      {passwordSaved === "set"
                        ? "تم تعيين كلمة المرور"
                        : "تم تغيير كلمة المرور"}
                    </p>
                  )}

                  <PasswordCodeReset
                    key={passwordFormKey}
                    idPrefix="change-password"
                    fixedEmail={accountEmail}
                    sendLabel="إرسال رمز إلى بريدك"
                    submitLabel="حفظ كلمة المرور"
                    onSuccess={handlePasswordSaved}
                  />
                </div>

                <Separator />
              </>
            )}

            {/* Marketing email — the in-product half of PDPL Art. 25's "clear
                mechanism to stop" (migration 167). Silent on a failed read:
                no state → no section. */}
            {marketingEmail.data && (
              <>
                <div
                  className="flex flex-col gap-3"
                  data-testid="marketing-email-section"
                >
                  <h3 className="text-sm font-semibold text-foreground">
                    البريد الإلكتروني
                  </h3>
                  <div className="flex items-start justify-between gap-4">
                    <label
                      htmlFor="marketing-email-switch"
                      className="text-sm leading-relaxed text-muted-foreground"
                    >
                      استلام محتوى ترويجي وتحديثات عبر البريد الإلكتروني. رسائل
                      حسابك (كتأكيد التسجيل وانتهاء الاشتراك) تصلك في كل الأحوال.
                    </label>
                    <Switch
                      id="marketing-email-switch"
                      checked={marketingEmail.data.marketing_opt_in}
                      onCheckedChange={(v) => updateMarketingEmail.mutate(v)}
                      disabled={updateMarketingEmail.isPending}
                      data-testid="marketing-email-switch"
                    />
                  </div>
                  {updateMarketingEmail.isError && (
                    <p className="text-sm text-destructive">
                      تعذّر حفظ التفضيل. حاول مرة أخرى.
                    </p>
                  )}
                </div>

                <Separator />
              </>
            )}

            <div className="flex flex-col gap-3">
              <h3 className="text-sm font-semibold text-foreground">الجلسات</h3>
              <p className="text-sm text-muted-foreground">
                إنهاء جميع الجلسات النشطة. قد تستغرق الأجهزة الأخرى حتى ساعة حتى
                تُغلق جلساتها بالكامل.
              </p>
              <Button
                variant="outline"
                className="w-full"
                onClick={() => setConfirmLogoutAll(true)}
                disabled={isLoggingOutAll}
                data-testid="logout-all-button"
              >
                {isLoggingOutAll && <Loader2 className="h-4 w-4 animate-spin" />}
                تسجيل الخروج من جميع الأجهزة
              </Button>
              {logoutAllError && (
                <p
                  className="text-sm text-destructive"
                  data-testid="logout-all-error"
                >
                  {logoutAllError}
                </p>
              )}
            </div>

            <Separator />

            <div className="flex flex-col gap-3">
              <h3 className="text-sm font-semibold text-destructive">
                منطقة الخطر
              </h3>
              <p className="text-sm text-muted-foreground">
                حذف الحساب نهائيًا بعد 30 يومًا، بما في ذلك جميع القضايا
                والمحادثات والمستندات.
              </p>
              <Button
                variant="destructive"
                className="w-full"
                onClick={() => setDeleteOpen(true)}
                data-testid="open-delete-account"
              >
                حذف الحساب
              </Button>
            </div>
          </div>
        </DialogContent>
      </Dialog>

      <AlertDialog open={confirmLogoutAll} onOpenChange={setConfirmLogoutAll}>
        <AlertDialogContent dir="rtl" lang="ar">
          <AlertDialogHeader>
            <AlertDialogTitle>تسجيل الخروج من جميع الأجهزة؟</AlertDialogTitle>
            <AlertDialogDescription>
              سيتم تسجيل خروجك من جميع الأجهزة بما فيها هذا الجهاز.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>إلغاء</AlertDialogCancel>
            <AlertDialogAction
              onClick={handleLogoutAll}
              className={cn(buttonVariants({ variant: "destructive" }))}
              data-testid="logout-all-confirm"
            >
              تسجيل الخروج
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>

      <DeleteAccountDialog
        open={deleteOpen}
        onOpenChange={setDeleteOpen}
        hasPasswordIdentity={hasPassword}
      />
    </>
  );
}
