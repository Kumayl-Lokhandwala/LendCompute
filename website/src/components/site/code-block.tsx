"use client";

import { Check, Copy } from "lucide-react";
import { useState } from "react";

import { cn } from "@/lib/utils";

/** Code snippet with a copy button. Lines starting with "#" render as comments; shell snippets get a prompt. */
export function CodeBlock({
  code,
  title,
  className,
  shell = true,
}: {
  code: string;
  title?: string;
  className?: string;
  shell?: boolean;
}) {
  const [copied, setCopied] = useState(false);
  const runnable = shell
    ? code
        .split("\n")
        .filter((line) => line.trim() && !line.trim().startsWith("#"))
        .join("\n")
    : code;

  async function copy() {
    try {
      await navigator.clipboard.writeText(runnable);
      setCopied(true);
      setTimeout(() => setCopied(false), 1600);
    } catch {
      // Clipboard can be unavailable (insecure context); selecting the text still works.
    }
  }

  return (
    // Code stays dark in both themes: "dark" scopes the dark palette to this block.
    <div className={cn("dark group relative overflow-hidden rounded-xl border bg-[oklch(0.15_0.007_265)] text-foreground", className)}>
      {title && (
        <div className="flex items-center justify-between border-b px-4 py-2 text-xs text-muted-foreground">
          <span className="font-mono">{title}</span>
        </div>
      )}
      <button
        type="button"
        onClick={copy}
        aria-label={copied ? "Copied" : "Copy to clipboard"}
        className={cn(
          "absolute right-2.5 flex size-8 cursor-pointer items-center justify-center rounded-md border bg-background/80 text-muted-foreground opacity-0 backdrop-blur transition group-hover:opacity-100 hover:text-foreground focus-visible:opacity-100",
          title ? "top-[2.6rem]" : "top-2.5",
          copied && "opacity-100 text-brand",
        )}
      >
        {copied ? <Check className="size-4" /> : <Copy className="size-4" />}
      </button>
      <pre className="overflow-x-auto p-4 pr-14 font-mono text-[13px] leading-6">
        <code>
          {code.split("\n").map((line, index) => {
            const trimmed = line.trim();
            if (trimmed.startsWith("#")) {
              return (
                <span key={index} className="block text-muted-foreground/60">
                  {line || " "}
                </span>
              );
            }
            return (
              <span key={index} className="block text-foreground/90">
                {shell && trimmed ? <span className="mr-3 select-none text-brand/70">$</span> : null}
                {line || " "}
              </span>
            );
          })}
        </code>
      </pre>
    </div>
  );
}
