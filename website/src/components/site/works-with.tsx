import { Apple, Binary, Box, Braces, Coffee, Cog, Container, FileCode, Hexagon, Monitor, Network, Terminal } from "lucide-react";

import { Marquee } from "@/components/ui/marquee";

const items = [
  { icon: Container, label: "Docker" },
  { icon: Box, label: "Podman" },
  { icon: Network, label: "Tailscale" },
  { icon: FileCode, label: "Python" },
  { icon: Hexagon, label: "Node.js" },
  { icon: Braces, label: "Go" },
  { icon: Cog, label: "Rust" },
  { icon: Coffee, label: "Java" },
  { icon: Binary, label: "C / C++" },
  { icon: Apple, label: "macOS" },
  { icon: Monitor, label: "Windows (WSL 2)" },
  { icon: Terminal, label: "Linux" },
];

export function WorksWith() {
  return (
    <section aria-label="Works with" className="border-y bg-foreground/[0.02] py-6">
      <div className="mx-auto max-w-6xl px-6">
        <p className="mb-4 text-center text-xs tracking-[0.18em] text-muted-foreground/70 uppercase">Works with what you already use</p>
        <div className="relative">
          <Marquee pauseOnHover className="[--duration:32s] [--gap:3rem]">
            {items.map(({ icon: Icon, label }) => (
              <span key={label} className="flex items-center gap-2.5 text-[15px] font-medium text-muted-foreground">
                <Icon className="size-[18px] text-foreground/60" strokeWidth={1.6} />
                {label}
              </span>
            ))}
          </Marquee>
          <div className="pointer-events-none absolute inset-y-0 left-0 w-24 bg-gradient-to-r from-background" />
          <div className="pointer-events-none absolute inset-y-0 right-0 w-24 bg-gradient-to-l from-background" />
        </div>
      </div>
    </section>
  );
}
