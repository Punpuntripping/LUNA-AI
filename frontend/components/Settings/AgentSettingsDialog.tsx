"use client";

import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";

interface AgentSettingsDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
}

/**
 * إعدادات الوكلاء — added EMPTY on purpose (owner, settings regroup
 * 2026-12-15): the row takes its place in the menu now, its settings land
 * later. Until then the dialog says so in one line rather than pretending to
 * hold anything.
 */
export function AgentSettingsDialog({
  open,
  onOpenChange,
}: AgentSettingsDialogProps) {
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent
        className="max-w-md"
        presentation="mobileSheet"
        dir="rtl"
        lang="ar"
        data-testid="agent-settings-dialog"
      >
        <DialogHeader>
          <DialogTitle>إعدادات الوكلاء</DialogTitle>
          <DialogDescription>لا توجد إعدادات بعد.</DialogDescription>
        </DialogHeader>
      </DialogContent>
    </Dialog>
  );
}
