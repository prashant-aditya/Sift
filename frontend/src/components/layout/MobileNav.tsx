"use client";

import { useState } from "react";
import { Menu } from "lucide-react";
import { Button } from "@/components/ui/button";
import {
  Sheet,
  SheetTrigger,
  SheetContent,
  SheetTitle,
} from "@/components/ui/sheet";
import { AppRail } from "@/components/layout/AppRail";
import type { Session } from "@/types/session";

interface MobileNavProps {
  sessions: Session[];
  isLoading: boolean;
  onArchive: (id: string) => void;
}

/** Below 1024 px the app rail opens as a drawer from the left. */
export function MobileNav({ sessions, isLoading, onArchive }: MobileNavProps) {
  const [open, setOpen] = useState(false);

  return (
    <div className="lg:hidden">
      <Sheet open={open} onOpenChange={setOpen}>
        <SheetTrigger
          render={
            <Button
              variant="ghost"
              size="icon"
              className="touch-target"
              aria-label="Open menu"
            />
          }
        >
          <Menu className="size-5" />
        </SheetTrigger>
        <SheetContent
          side="left"
          className="w-[280px] max-w-[85vw] bg-sidebar p-0 sm:max-w-[280px]"
          showCloseButton
        >
          <SheetTitle className="sr-only">Menu</SheetTitle>
          <AppRail
            sessions={sessions}
            isLoading={isLoading}
            onArchive={onArchive}
            onNavigate={() => setOpen(false)}
          />
        </SheetContent>
      </Sheet>
    </div>
  );
}
