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
import { apiErrorMessage, apiFetchBlob } from "@/lib/api";

type ExportFormat = "markdown" | "json";

function toSafeFilename(input: string): string {
  return input
    .trim()
    .replace(/[\/\\?%*:|"<>]/g, "-")
    .replace(/\s+/g, " ")
    .slice(0, 120);
}

async function downloadBlob(blob: Blob, filename: string) {
  const url = URL.createObjectURL(blob);
  try {
    const a = document.createElement("a");
    a.href = url;
    a.download = filename;
    a.rel = "noopener";
    document.body.appendChild(a);
    a.click();
    a.remove();
  } finally {
    URL.revokeObjectURL(url);
  }
}

export function ExportMenu({
  sessionId,
  sessionTitle,
}: {
  sessionId: string;
  sessionTitle: string;
}) {
  async function exportSession(format: ExportFormat): Promise<string> {
    const blob = await apiFetchBlob(
      `/api/v1/sessions/${encodeURIComponent(sessionId)}/export?format=${encodeURIComponent(
        format,
      )}`,
      { method: "GET" },
    );

    const base = toSafeFilename(sessionTitle || `session-${sessionId}`);
    const filename = format === "markdown" ? `${base}.md` : `${base}.json`;
    await downloadBlob(blob, filename);
    return filename;
  }

  async function exportObsidian(): Promise<string> {
    const blob = await apiFetchBlob(
      `/api/v1/knowledge/export?format=${encodeURIComponent("obsidian")}`,
      { method: "GET" },
    );
    const filename = "sift-obsidian-vault.zip";
    await downloadBlob(blob, filename);
    return filename;
  }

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
            onClick={() => run("Markdown export", () => exportSession("markdown"))}
          >
            <FileText className="size-4" />
            Export as Markdown
          </DropdownMenuItem>
          <DropdownMenuItem
            onClick={() => run("JSON export", () => exportSession("json"))}
          >
            <FileJson className="size-4" />
            Export as JSON
          </DropdownMenuItem>
        </DropdownMenuGroup>
        <DropdownMenuSeparator />
        <DropdownMenuGroup>
          <DropdownMenuLabel>All your knowledge</DropdownMenuLabel>
          <DropdownMenuItem
            onClick={() => run("Obsidian vault export", exportObsidian)}
          >
            <Vault className="size-4" />
            Export to Obsidian
          </DropdownMenuItem>
        </DropdownMenuGroup>
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

