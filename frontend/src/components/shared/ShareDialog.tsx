"use client";

import { useEffect, useMemo, useState } from "react";
import { Copy, Link2, Link2Off, Share2, UserMinus, Users } from "lucide-react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from "@/components/ui/dialog";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Input } from "@/components/ui/input";
import { Avatar, AvatarFallback, AvatarImage } from "@/components/ui/avatar";
import { Badge } from "@/components/ui/badge";
import { apiErrorMessage, apiFetch } from "@/lib/api";

type ShareRole = "viewer" | "editor";

export type Collaborator = {
  id: string;
  email?: string | null;
  name?: string | null;
  avatar_url?: string | null;
  role?: ShareRole | null;
  joined_at?: string | null;
};

type ShareResponse = {
  url?: string;
  token?: string;
  collaborators?: Collaborator[];
};

function initialsFor(nameOrEmail?: string | null): string {
  const raw = (nameOrEmail ?? "").trim();
  if (!raw) return "U";
  const parts = raw.split(/\s+/).filter(Boolean);
  if (parts.length >= 2) return `${parts[0][0]}${parts[1][0]}`.toUpperCase();
  const left = raw.includes("@") ? raw.split("@")[0] : raw;
  return left.slice(0, 2).toUpperCase();
}

export function ShareDialog({
  sessionId,
  sessionTitle,
  onCollaboratorsChange,
}: {
  sessionId: string;
  sessionTitle: string;
  onCollaboratorsChange?: (collaborators: Collaborator[]) => void;
}) {
  const [open, setOpen] = useState(false);
  const [role, setRole] = useState<ShareRole>("viewer");
  const [isGenerating, setIsGenerating] = useState(false);
  const [shareUrl, setShareUrl] = useState<string>("");
  const [error, setError] = useState<string>("");
  const [collaborators, setCollaborators] = useState<Collaborator[]>([]);

  const title = useMemo(
    () => sessionTitle?.trim() || `Session ${sessionId}`,
    [sessionId, sessionTitle],
  );

  useEffect(() => {
    if (!open) return;
    setError("");
    (async () => {
      try {
        const data = await apiFetch<{ collaborators: Collaborator[] }>(
          `/api/v1/sessions/${encodeURIComponent(sessionId)}/collaborators`,
        );
        setCollaborators(data.collaborators ?? []);
        onCollaboratorsChange?.(data.collaborators ?? []);
      } catch {
        // Endpoint may not exist yet; don't block the dialog.
      }
    })();
  }, [open, onCollaboratorsChange, sessionId]);

  async function generateLink() {
    setIsGenerating(true);
    setError("");
    try {
      const res = await apiFetch<ShareResponse>(
        `/api/v1/sessions/${encodeURIComponent(sessionId)}/share`,
        {
          method: "POST",
          body: JSON.stringify({ role }),
        },
      );

      const urlFromApi = res.url?.trim();
      const token = res.token?.trim();

      const fallback =
        typeof window !== "undefined"
          ? `${window.location.origin}/session/${encodeURIComponent(sessionId)}${
              token ? `?share=${encodeURIComponent(token)}` : ""
            }`
          : "";

      const nextUrl = urlFromApi || fallback;
      setShareUrl(nextUrl);

      const nextCollaborators = res.collaborators ?? collaborators;
      if (res.collaborators) {
        setCollaborators(nextCollaborators);
        onCollaboratorsChange?.(nextCollaborators);
      }
    } catch (e) {
      setError(apiErrorMessage(e, "Couldn't create a share link."));
    } finally {
      setIsGenerating(false);
    }
  }

  async function copyLink() {
    setError("");
    try {
      await navigator.clipboard.writeText(shareUrl);
      toast.success("Link copied", {
        description: role === "editor" ? "Anyone with it can add follow-ups." : "Anyone with it can read this session.",
      });
    } catch {
      setError("Couldn't copy to clipboard. Please copy the link manually.");
      toast.error("Couldn't copy the link");
    }
  }

  async function turnOffLinks() {
    setError("");
    try {
      await apiFetch(`/api/v1/sessions/${encodeURIComponent(sessionId)}/share`, {
        method: "DELETE",
      });
      setShareUrl("");
      toast.success("Share links turned off", {
        description: "People who already joined keep access until you remove them.",
      });
    } catch (e) {
      setError(apiErrorMessage(e, "Couldn't turn off the links."));
    }
  }

  async function removeCollaborator(person: Collaborator) {
    setError("");
    try {
      await apiFetch(
        `/api/v1/sessions/${encodeURIComponent(sessionId)}/collaborators/${encodeURIComponent(person.id)}`,
        { method: "DELETE" },
      );
      const next = collaborators.filter((c) => c.id !== person.id);
      setCollaborators(next);
      onCollaboratorsChange?.(next);
      toast.success(`Removed ${person.email || "collaborator"}`);
    } catch (e) {
      setError(apiErrorMessage(e, "Couldn't remove that person."));
    }
  }

  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <DialogTrigger
        render={
          <Button
            variant="outline"
            size="sm"
            className="touch-target"
            aria-label="Share session"
          />
        }
      >
        <Share2 className="size-4" />
        Share
      </DialogTrigger>

      <DialogContent className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            <Users className="size-4 text-muted-foreground" aria-hidden="true" />
            Share “{title}”
          </DialogTitle>
          <DialogDescription>
            Anyone who opens the link while signed in joins with this access.
            Viewers can read; editors can also add follow-up questions.
          </DialogDescription>
        </DialogHeader>

        {collaborators.length > 0 && (
          <div className="space-y-2">
            <div className="text-xs font-medium text-muted-foreground">People with access</div>
            <ul aria-label="People with access" className="max-h-40 space-y-1 overflow-y-auto">
              {collaborators.map((c) => {
                const label = c.name || c.email || "Collaborator";
                return (
                  <li
                    key={c.id}
                    className="flex items-center gap-2 rounded-md border bg-muted/30 px-2 py-1.5"
                  >
                    <Avatar size="sm" aria-hidden="true">
                      {c.avatar_url ? <AvatarImage src={c.avatar_url} alt="" /> : null}
                      <AvatarFallback>{initialsFor(label)}</AvatarFallback>
                    </Avatar>
                    <span className="min-w-0 flex-1 truncate text-sm">{label}</span>
                    <Badge variant="outline" className="shrink-0 capitalize">
                      {c.role ?? "viewer"}
                    </Badge>
                    <Button
                      type="button"
                      variant="ghost"
                      size="icon-sm"
                      onClick={() => removeCollaborator(c)}
                      aria-label={`Remove ${label}`}
                    >
                      <UserMinus className="size-4" />
                    </Button>
                  </li>
                );
              })}
            </ul>
          </div>
        )}

        <div className="space-y-2">
          <div className="text-xs font-medium text-muted-foreground">
            Access level
          </div>
          <Select
            items={[
              { value: "viewer", label: "Viewer" },
              { value: "editor", label: "Editor" },
            ]}
            value={role}
            onValueChange={(v) => {
              setRole(v as ShareRole);
              setShareUrl("");
            }}
          >
            <SelectTrigger className="w-full" aria-label="Access level">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="viewer">Viewer</SelectItem>
              <SelectItem value="editor">Editor</SelectItem>
            </SelectContent>
          </Select>
        </div>

        <div className="space-y-2">
          <div className="text-xs font-medium text-muted-foreground">Link</div>
          <div className="flex gap-2">
            <Input
              value={shareUrl}
              placeholder="Generate a link to share"
              readOnly
              aria-label="Share link"
            />
            <Button
              type="button"
              variant="outline"
              size="icon"
              onClick={copyLink}
              disabled={!shareUrl}
              aria-label="Copy link"
              className="touch-target"
            >
              <Copy className="size-4" />
            </Button>
          </div>
          {error && <p className="text-xs text-destructive">{error}</p>}
        </div>

        <DialogFooter className="gap-2 sm:justify-between">
          <Button type="button" variant="ghost" onClick={turnOffLinks}>
            <Link2Off className="size-4" />
            Turn off links
          </Button>
          <Button
            type="button"
            onClick={generateLink}
            disabled={isGenerating}
          >
            <Link2 className="size-4" />
            {isGenerating ? "Generating..." : "Generate Link"}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

