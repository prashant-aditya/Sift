"use client";

import { Download, FileJson, FileText, Vault } from "lucide-react";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuGroup,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { toast } from "sonner";
import { apiErrorMessage } from "@/lib/api";
import { exportKnowledge, exportSession } from "@/lib/download";

export function ExportMenu({
  sessionId,
  sessionTitle,
}: {
  sessionId: string;
  sessionTitle: string;
}) {
  function run(label: string, task: () => Promise<string>) {
    toast.promise(task(), {
      loading: `Preparing ${label}…`,
      success: (filename) => `Downloaded ${filename}`,
      error: (error: unknown) =>
        `${label} failed: ${apiErrorMessage(error, "Export failed.")}`,
    });
  }

  return (
    <DropdownMenu>
      <DropdownMenuTrigger
        render={
          <Button
            variant="outline"
            size="sm"
            className="touch-target"
            aria-label="Export session"
          />
        }
      >
        <Download className="size-4" />
        Export
      </DropdownMenuTrigger>

      <DropdownMenuContent align="end" side="bottom" sideOffset={8}>
        {/* Base UI requires group labels to sit inside a group. */}
        <DropdownMenuGroup>
          <DropdownMenuLabel>This session</DropdownMenuLabel>
          <DropdownMenuItem
            onClick={() => run("Markdown export", () => exportSession(sessionId, sessionTitle, "markdown"))}
          >
            <FileText className="size-4" />
            Export as Markdown
          </DropdownMenuItem>
          <DropdownMenuItem
            onClick={() => run("JSON export", () => exportSession(sessionId, sessionTitle, "json"))}
          >
            <FileJson className="size-4" />
            Export as JSON
          </DropdownMenuItem>
        </DropdownMenuGroup>
        <DropdownMenuSeparator />
        <DropdownMenuGroup>
          <DropdownMenuLabel>All your knowledge</DropdownMenuLabel>
          <DropdownMenuItem
            onClick={() => run("Obsidian vault export", () => exportKnowledge("obsidian"))}
          >
            <Vault className="size-4" />
            Export to Obsidian
          </DropdownMenuItem>
        </DropdownMenuGroup>
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

