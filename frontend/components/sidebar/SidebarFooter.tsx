"use client";

import { useState } from "react";
import {
  BookMarked,
  Bot,
  ChevronDown,
  CreditCard,
  Gauge,
  Info,
  LogOut,
  Settings,
  SlidersHorizontal,
  User,
  UserCog,
} from "lucide-react";
import { useRouter } from "next/navigation";
import { useAuthStore } from "@/stores/auth-store";
import { useUsageDialogStore } from "@/stores/usage-dialog-store";
import { useConversationSettingsDialogStore } from "@/stores/conversation-settings-dialog-store";
import { LEGAL_ROUTES } from "@/lib/legal";
import { userDisplayName } from "@/lib/user-name";
import { cn } from "@/lib/utils";
import { Button } from "@/components/ui/button";
import { Separator } from "@/components/ui/separator";
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import {
  Popover,
  PopoverContent,
  PopoverTrigger,
} from "@/components/ui/popover";
import { ThemeToggle } from "@/components/ui/theme-toggle";
import { AccountSettingsDialog } from "@/components/Settings/AccountSettingsDialog";
import { AgentSettingsDialog } from "@/components/Settings/AgentSettingsDialog";
import { SubscriptionDialog } from "@/components/Settings/SubscriptionDialog";
import { AnnouncementsBell } from "@/components/announcements/AnnouncementsBell";

/**
 * عن ريحان expandable — a mirror of the public header's «عن ريحان» dropdown
 * with «السياسات» folded in, so the settings popover reflects the header
 * instead of duplicating loose rows (bottom group reduced 5 → 3, 2026-08-02).
 */
const ABOUT_LINKS = [
  { label: "عن ريحان", href: "/about_us", testId: "sidebar-settings-about-hub" },
  { label: "لمن ريحان؟", href: "/audiences", testId: "sidebar-settings-audiences" },
  {
    label: "ريحان مقابل ChatGPT",
    href: "/vs-chatgpt",
    testId: "sidebar-settings-vs-chatgpt",
  },
  { label: "ريحان على جوالك", href: "/about_us/app", testId: "sidebar-settings-app" },
  {
    label: "الشروط والأحكام",
    href: LEGAL_ROUTES.terms,
    testId: "sidebar-settings-terms",
  },
  {
    label: "سياسة الخصوصية",
    href: LEGAL_ROUTES.privacy,
    testId: "sidebar-settings-privacy",
  },
] as const;

export function SidebarFooter() {
  const router = useRouter();
  const { user, logout } = useAuthStore();
  // «حدود الاستخدام» and «إعدادات المحادثة» are the two dialogs here NOT held
  // in local state: each is mounted once by the surrounding app shell and
  // opened from two places (this row and an edu lesson's action button). A
  // dialog mounted HERE is unreachable on a phone with the drawer closed —
  // the Sheet unmounts its children. See usage-dialog-store for the full note.
  const openUsageDialog = useUsageDialogStore((s) => s.open);
  const openConversationSettings = useConversationSettingsDialogStore(
    (s) => s.open,
  );
  const [agentsOpen, setAgentsOpen] = useState(false);
  const [subscriptionOpen, setSubscriptionOpen] = useState(false);
  const [accountOpen, setAccountOpen] = useState(false);
  const [aboutOpen, setAboutOpen] = useState(false);
  // CONTROLLED so closing it can also fold «عن ريحان» back up (below).
  const [settingsOpen, setSettingsOpen] = useState(false);

  const handleLogout = async () => {
    await logout();
    router.push("/login");
  };

  return (
    <div>
      <Separator />
      {/* The drawer's last row sits on the home indicator once the sidebar is a
          full-height sheet on a phone, so the bottom padding carries
          `env(safe-area-inset-bottom)` (0 everywhere else). */}
      <div className="flex items-center justify-between p-3 pb-[calc(0.75rem+env(safe-area-inset-bottom))]">
        <div className="flex items-center gap-2 min-w-0">
          <div className="flex h-7 w-7 max-md:h-9 max-md:w-9 shrink-0 items-center justify-center rounded-full bg-muted text-muted-foreground">
            <User className="h-3.5 w-3.5" />
          </div>
          <div className="min-w-0">
            <p className="text-xs font-medium text-sidebar-foreground truncate">
              {userDisplayName(user) || "مستخدم"}
            </p>
          </div>
        </div>

        <div className="flex items-center gap-1">
          <AnnouncementsBell />
          <Popover
            open={settingsOpen}
            onOpenChange={(open) => {
              setSettingsOpen(open);
              // Reopen collapsed — a stale-expanded عن ريحان section can push
              // the popover taller than a short viewport and clip its top rows.
              if (!open) setAboutOpen(false);
            }}
          >
            <Tooltip>
              <TooltipTrigger asChild>
                <PopoverTrigger asChild>
                  <Button
                    variant="ghost"
                    size="icon"
                    className="h-7 w-7 max-md:h-9 max-md:w-9 shrink-0 text-muted-foreground"
                    aria-label="الإعدادات"
                    data-testid="sidebar-settings-trigger"
                  >
                    <Settings className="h-3.5 w-3.5" />
                  </Button>
                </PopoverTrigger>
              </TooltipTrigger>
              <TooltipContent side="top">
                <p>الإعدادات</p>
              </TooltipContent>
            </Tooltip>
            <PopoverContent
              side="top"
              align="end"
              className="max-h-[min(80dvh,34rem)] w-72 max-w-[calc(100vw-2rem)] overflow-y-auto"
              data-testid="sidebar-settings-popover"
            >
              <div className="flex flex-col gap-3" dir="rtl">
                <Button
                  variant="ghost"
                  className="w-full justify-between gap-2 px-2 text-sm font-medium"
                  onClick={openConversationSettings}
                  data-testid="sidebar-settings-conversation-trigger"
                >
                  <span className="flex items-center gap-2">
                    <SlidersHorizontal className="h-4 w-4" />
                    إعدادات المحادثة
                  </span>
                  <span className="text-muted-foreground">›</span>
                </Button>
                {/* Empty for now (owner, 2026-12-15) — the row holds its place
                    beside إعدادات المحادثة; the settings land later. */}
                <Button
                  variant="ghost"
                  className="w-full justify-between gap-2 px-2 text-sm font-medium"
                  onClick={() => setAgentsOpen(true)}
                  data-testid="sidebar-settings-agents-trigger"
                >
                  <span className="flex items-center gap-2">
                    <Bot className="h-4 w-4" />
                    إعدادات الوكلاء
                  </span>
                  <span className="text-muted-foreground">›</span>
                </Button>
                <Button
                  variant="ghost"
                  className="w-full justify-between gap-2 px-2 text-sm font-medium"
                  onClick={openUsageDialog}
                  data-testid="sidebar-settings-usage-trigger"
                >
                  <span className="flex items-center gap-2">
                    <Gauge className="h-4 w-4" />
                    حدود الاستخدام
                  </span>
                  <span className="text-muted-foreground">›</span>
                </Button>
                {/* ONE place to manage the subscription (owner, 2026-12-15).
                    This row used to open the public /pricing page while the
                    plan, cancel and stored card sat in إعدادات الحساب and the
                    receipts in their own row; all of it is this dialog now —
                    the 24h refund button included, in its «سجل المدفوعات» tab,
                    so it stays findable without an email to support. */}
                <Button
                  variant="ghost"
                  className="w-full justify-between gap-2 px-2 text-sm font-medium"
                  onClick={() => setSubscriptionOpen(true)}
                  data-testid="sidebar-settings-subscription-trigger"
                >
                  <span className="flex items-center gap-2">
                    <CreditCard className="h-4 w-4" />
                    ترقية باقتك
                  </span>
                  <span className="text-muted-foreground">›</span>
                </Button>
                <Button
                  variant="ghost"
                  className="w-full justify-between gap-2 px-2 text-sm font-medium"
                  onClick={() => setAccountOpen(true)}
                  data-testid="sidebar-settings-account"
                >
                  <span className="flex items-center gap-2">
                    <UserCog className="h-4 w-4" />
                    إعدادات الحساب
                  </span>
                  <span className="text-muted-foreground">›</span>
                </Button>
                {/* «المكتبة القانونية» was previously kept OUT of this popover
                    on the reasoning that settings is for account-level actions
                    and the library is a content surface reachable from the
                    global header. Added back by owner request (2026-08-16) —
                    the header is not visible from inside the chat shell, which
                    is where users actually are when they want it. «مكتبتي»
                    stays out; it is still a sidebar tab. */}
                <Button
                  variant="ghost"
                  className="w-full justify-between gap-2 px-2 text-sm font-medium"
                  onClick={() => window.open("/library", "_blank")}
                  data-testid="sidebar-settings-library"
                >
                  <span className="flex items-center gap-2">
                    <BookMarked className="h-4 w-4" />
                    المكتبة القانونية
                  </span>
                  <span className="text-muted-foreground">›</span>
                </Button>
                <Separator />
                {/* Bottom group = «عن ريحان» alone, an expandable mirroring
                    the public header (السياسات folded in). «اكتشف ريحان» (the
                    lessons flyout, with «تغيير المهنة») and «ثبّت ريحان على
                    جوالك» were removed in the 2026-12-15 regroup, as was
                    «تفعيل برمز» (its field moved into ترقية باقتك). The lessons
                    still drip in chat and live at /learn. */}
                <div>
                  <Button
                    variant="ghost"
                    className="w-full justify-between gap-2 px-2 text-sm font-medium"
                    onClick={() => setAboutOpen((open) => !open)}
                    aria-expanded={aboutOpen}
                    data-testid="sidebar-settings-about"
                  >
                    <span className="flex items-center gap-2">
                      <Info className="h-4 w-4" />
                      عن ريحان والسياسات
                    </span>
                    <ChevronDown
                      className={cn(
                        "h-4 w-4 text-muted-foreground transition-transform",
                        aboutOpen && "rotate-180",
                      )}
                    />
                  </Button>
                  {aboutOpen && (
                    <div className="flex flex-col gap-0.5 pb-1 pe-2 ps-8">
                      {ABOUT_LINKS.map((link) => (
                        <button
                          key={link.href}
                          type="button"
                          onClick={() => window.open(link.href, "_blank")}
                          data-testid={link.testId}
                          className="rounded-md px-2 py-1.5 text-start text-sm text-muted-foreground transition-colors hover:bg-accent hover:text-foreground"
                        >
                          {link.label}
                        </button>
                      ))}
                    </div>
                  )}
                </div>
              </div>
            </PopoverContent>
          </Popover>
          {/* «حدود الاستخدام» and «إعدادات المحادثة» are NOT mounted here —
              they live in SidebarDialogs, outside the mobile Sheet, because
              edu lesson buttons must be able to open them with the drawer
              shut. The three below are sidebar-only and stay local. */}
          <AgentSettingsDialog open={agentsOpen} onOpenChange={setAgentsOpen} />
          <SubscriptionDialog
            open={subscriptionOpen}
            onOpenChange={setSubscriptionOpen}
          />
          <AccountSettingsDialog
            open={accountOpen}
            onOpenChange={setAccountOpen}
          />
          <ThemeToggle />
          <Tooltip>
            <TooltipTrigger asChild>
              <Button
                variant="ghost"
                size="icon"
                className="h-7 w-7 max-md:h-9 max-md:w-9 shrink-0 text-muted-foreground hover:text-destructive"
                onClick={handleLogout}
                aria-label="تسجيل الخروج"
              >
                <LogOut className="h-3.5 w-3.5" />
              </Button>
            </TooltipTrigger>
            <TooltipContent side="top">
              <p>تسجيل الخروج</p>
            </TooltipContent>
          </Tooltip>
        </div>
      </div>
    </div>
  );
}
