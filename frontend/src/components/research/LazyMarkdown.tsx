"use client";

import { Suspense, lazy } from "react";
import type { MarkdownProps } from "./Markdown";

const load = () => import("./Markdown");
const Markdown = lazy(load);

/** Starts loading the Markdown renderer early, e.g. when a run starts, so
 *  the first answer token doesn't wait for it. */
export function preloadMarkdown(): void {
  void load();
}

/** `Markdown`, loaded on first use (keeps the parser out of every page's
 *  initial JavaScript). Until it arrives, the text shows as plain text. */
export function LazyMarkdown(props: MarkdownProps) {
  return (
    <Suspense fallback={<div className="whitespace-pre-wrap">{props.children}</div>}>
      <Markdown {...props} />
    </Suspense>
  );
}
