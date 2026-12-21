"use client";

import { CheckCircle2, Laptop, Monitor, Send, Server, ShieldCheck, TerminalSquare, UserPlus } from "lucide-react";
import { forwardRef, useRef } from "react";

import { SectionHeading } from "@/components/site/section-heading";
import { AnimatedBeam } from "@/components/ui/animated-beam";
import { cn } from "@/lib/utils";

const Node = forwardRef<HTMLDivElement, { className?: string; children: React.ReactNode; label: string; sub?: string }>(
  ({ className, children, label, sub }, ref) => (
    <div className="flex flex-col items-center gap-2.5">
      <div
        ref={ref}
        className={cn(
          "z-10 flex size-14 items-center justify-center rounded-2xl border bg-card shadow-[0_0_30px_-12px] shadow-brand/40 sm:size-16",
          className,
        )}
      >
        {children}
      </div>
      <div className="text-center">
        <div className="text-sm font-medium">{label}</div>
        {sub && <div className="text-xs text-muted-foreground">{sub}</div>}
      </div>
    </div>
  ),
);
Node.displayName = "Node";

const steps = [
  {
    icon: Server,
    title: "Run the coordinator",
    body: "One command sets up your machine, generates tokens and publishes it privately to your tailnet over HTTPS.",
  },
  {
    icon: UserPlus,
    title: "Friends join",
    body: "They accept your Tailscale share invite, install Docker or Podman, clone the repo and run the worker setup. It prints a pairing code.",
  },
  {
    icon: ShieldCheck,
    title: "You approve",
    body: "Type the code they read to you. Only then can their machine take work, and you can revoke it any time.",
  },
  {
    icon: Send,
    title: "Send work",
    body: "mesh run or mesh map with any command, in any of seven languages. Logs stream live; outputs come back to your folder.",
  },
];

export function HowItWorks() {
  const container = useRef<HTMLDivElement>(null);
  const you = useRef<HTMLDivElement>(null);
  const coordinator = useRef<HTMLDivElement>(null);
  const friendA = useRef<HTMLDivElement>(null);
  const friendB = useRef<HTMLDivElement>(null);
  const friendC = useRef<HTMLDivElement>(null);
  // CSS variables, so the beams follow the theme.
  const beam = { gradientStartColor: "var(--brand)", gradientStopColor: "var(--brand-2)", pathColor: "var(--foreground)", pathOpacity: 0.1 };

  return (
    <section id="how-it-works" className="relative py-20 sm:py-28">
      <div className="mx-auto max-w-6xl px-6">
        <SectionHeading
          eyebrow="How it works"
          title="A private grid in four steps"
          description="Workers only make outbound connections over your Tailscale network, so nobody opens a port or touches their router."
        />

        <div
          ref={container}
          className="relative mx-auto mt-16 flex max-w-4xl items-center justify-between overflow-hidden rounded-3xl border bg-[radial-gradient(ellipse_at_center,var(--glow),transparent_70%)] px-6 pt-14 pb-28 sm:px-16 sm:pb-14"
        >
          {/* The CLI and the coordinator run on the same machine: yours. */}
          <div className="relative flex items-center gap-10 rounded-2xl border border-dashed border-foreground/15 px-4 pt-8 pb-4 sm:gap-24 sm:px-6">
            <span className="absolute top-2.5 left-4 text-[10px] tracking-[0.16em] text-muted-foreground/70 uppercase">
              Your machine
            </span>
            <Node ref={you} label="mesh CLI" sub="and dashboard">
              <TerminalSquare className="size-6 text-brand" strokeWidth={1.6} />
            </Node>
            <Node ref={coordinator} label="Coordinator" sub="queue · approvals" className="size-16 sm:size-20">
              <Server className="size-7 text-foreground" strokeWidth={1.5} />
            </Node>
          </div>
          <div className="flex flex-col gap-7">
            <Node ref={friendA} label="Sam's laptop" sub="6 cores shared">
              <Laptop className="size-6 text-muted-foreground" strokeWidth={1.6} />
            </Node>
            <Node ref={friendB} label="Maya's laptop" sub="idle 12 min">
              <Laptop className="size-6 text-muted-foreground" strokeWidth={1.6} />
            </Node>
            <Node ref={friendC} label="Leo's desktop" sub="overnight only">
              <Monitor className="size-6 text-muted-foreground" strokeWidth={1.6} />
            </Node>
          </div>
          <AnimatedBeam containerRef={container} fromRef={you} toRef={coordinator} duration={4} {...beam} />
          {/* Workers connect out to the coordinator and pull work; nothing ever connects to a laptop. */}
          <AnimatedBeam containerRef={container} fromRef={friendA} toRef={coordinator} curvature={-50} duration={5} {...beam} />
          <AnimatedBeam containerRef={container} fromRef={friendB} toRef={coordinator} duration={5} delay={0.6} {...beam} />
          <AnimatedBeam containerRef={container} fromRef={friendC} toRef={coordinator} curvature={50} duration={5} delay={1.2} {...beam} />
          <div className="absolute inset-x-0 bottom-4 px-4 text-center text-[11px] tracking-[0.16em] text-muted-foreground/60 uppercase">
            Workers connect out and pull jobs · WireGuard-encrypted · No router ports opened
          </div>
        </div>

        <ol className="mt-12 grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
          {steps.map(({ icon: Icon, title, body }, index) => (
            <li key={title} className="relative rounded-2xl border bg-card/40 p-6">
              <div className="mb-4 flex items-center justify-between">
                <Icon className="size-5 text-brand" strokeWidth={1.7} />
                <span className="font-mono text-xs text-muted-foreground/60">0{index + 1}</span>
              </div>
              <h3 className="font-semibold tracking-tight">{title}</h3>
              <p className="mt-2 text-sm leading-relaxed text-muted-foreground">{body}</p>
            </li>
          ))}
        </ol>
        <p className="mt-6 flex items-center justify-center gap-2 text-sm text-muted-foreground">
          <CheckCircle2 className="size-4 text-emerald-400" />
          When the owner comes back, the job moves to the next free machine, resuming from its last checkpoint if it saves one.
        </p>
      </div>
    </section>
  );
}
