import { cn } from "@/lib/utils";

/** Three linked nodes: a tiny compute cluster. */
export function LogoMark({ className }: { className?: string }) {
  return (
    <svg viewBox="0 0 32 32" fill="none" aria-hidden className={cn("size-7 text-foreground", className)}>
      <defs>
        <linearGradient id="lc-logo" x1="4" y1="4" x2="28" y2="28" gradientUnits="userSpaceOnUse">
          <stop style={{ stopColor: "var(--brand)" }} />
          <stop offset="1" style={{ stopColor: "var(--brand-2)" }} />
        </linearGradient>
      </defs>
      <rect x="0.5" y="0.5" width="31" height="31" rx="9" fill="currentColor" fillOpacity="0.04" stroke="currentColor" strokeOpacity="0.12" />
      <path d="M10 21.5 16 9.5l6 12M10 21.5h12" stroke="url(#lc-logo)" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" />
      <circle cx="16" cy="9.5" r="2.6" fill="url(#lc-logo)" />
      <circle cx="10" cy="21.5" r="2.6" fill="url(#lc-logo)" />
      <circle cx="22" cy="21.5" r="2.6" fill="url(#lc-logo)" />
    </svg>
  );
}

export function Logo({ className }: { className?: string }) {
  return (
    <span className={cn("flex items-center gap-2.5", className)}>
      <LogoMark />
      <span className="text-[15px] font-semibold tracking-tight">LendCompute</span>
    </span>
  );
}
