"use client";

import ReactMarkdown, { type Components } from "react-markdown";
import remarkGfm from "remark-gfm";

// The only plugin: GitHub tables, lists and strikethrough in answers.
const PLUGINS = [remarkGfm];

export interface MarkdownProps {
  children: string;
  components?: Components;
}

/** An answer rendered from Markdown. Load it through `LazyMarkdown`: the
 *  parser is about 60 KB gzipped and only pages showing an answer need it. */
export default function Markdown({ children, components }: MarkdownProps) {
  return (
    <ReactMarkdown remarkPlugins={PLUGINS} components={components}>
      {children}
    </ReactMarkdown>
  );
}
