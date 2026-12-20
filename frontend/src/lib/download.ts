import { apiFetchBlob } from "@/lib/api";

/** A filename without characters that file systems reject. */
export function toSafeFilename(input: string): string {
  return input
    .trim()
    .replace(/[\/\\?%*:|"<>]/g, "-")
    .replace(/\s+/g, " ")
    .slice(0, 120);
}

/** Saves a blob through a temporary link. */
export async function downloadBlob(blob: Blob, filename: string): Promise<void> {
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

/** Downloads one session as Markdown or JSON; returns the filename. */
export async function exportSession(
  sessionId: string,
  sessionTitle: string,
  format: "markdown" | "json",
): Promise<string> {
  const blob = await apiFetchBlob(
    `/api/v1/sessions/${encodeURIComponent(sessionId)}/export?format=${encodeURIComponent(format)}`,
    { method: "GET" },
  );
  const base = toSafeFilename(sessionTitle || `session-${sessionId}`);
  const filename = format === "markdown" ? `${base}.md` : `${base}.json`;
  await downloadBlob(blob, filename);
  return filename;
}

/** Downloads all your knowledge as an Obsidian vault (ZIP) or JSON; returns the filename. */
export async function exportKnowledge(format: "obsidian" | "json"): Promise<string> {
  const blob = await apiFetchBlob(
    `/api/v1/knowledge/export?format=${encodeURIComponent(format)}`,
    { method: "GET" },
  );
  const filename = format === "obsidian" ? "sift-obsidian-vault.zip" : "sift-knowledge.json";
  await downloadBlob(blob, filename);
  return filename;
}
