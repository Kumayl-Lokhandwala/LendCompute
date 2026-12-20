"use client";

import { AnimatedSpan, Terminal, TypingAnimation } from "@/components/ui/terminal";
import { BorderBeam } from "@/components/ui/border-beam";

/** A replay of a typical `mesh run`, matching the CLI's real output format. */
export function HeroTerminal() {
  return (
    <div className="relative mt-16 w-full max-w-3xl sm:mt-20">
      <div className="absolute -inset-x-10 -top-10 -bottom-10 -z-10 rounded-[2rem] bg-gradient-to-b from-brand/15 via-brand-2/10 to-transparent blur-3xl" />
      {/* The terminal stays dark in both themes ("dark" scopes the dark palette to it). */}
      <div className="dark relative overflow-hidden rounded-2xl border bg-[oklch(0.15_0.007_265)] text-left text-foreground shadow-2xl shadow-[var(--shadow)] backdrop-blur">
        <Terminal className="max-h-none max-w-none rounded-2xl border-0 bg-transparent">
          <TypingAnimation className="text-foreground" duration={35}>
            $ mesh run examples/tiny-llm
          </TypingAnimation>
          <AnimatedSpan className="text-muted-foreground">bundle 7d5dc5d8f5d8: 5 files, 0.1 MiB (uploaded)</AnimatedSpan>
          <AnimatedSpan className="text-brand">✔ submitted 476c84fc → sam-thinkpad (6 cores, 2 GiB)</AnimatedSpan>
          <AnimatedSpan className="text-muted-foreground">[mesh] reusing cached environment b0d568e70e7c</AnimatedSpan>
          <AnimatedSpan className="text-foreground/80">model: 0.83M parameters, 6 threads</AnimatedSpan>
          <AnimatedSpan className="text-foreground/80">step   500/2000  train 2.41  val 2.43  (4.8 steps/s)</AnimatedSpan>
          <AnimatedSpan className="text-amber-300/90">[mesh] owner is back: checkpoint saved, moving to another machine</AnimatedSpan>
          <AnimatedSpan className="text-muted-foreground">=== attempt 2 on maya-mbp: resumed from step 731 ===</AnimatedSpan>
          <AnimatedSpan className="text-foreground/80">step  2000/2000  train 2.18  val 2.20  (5.1 steps/s)</AnimatedSpan>
          <AnimatedSpan className="text-emerald-400">✔ completed · 4 files downloaded to mesh-results/tiny-llm</AnimatedSpan>
        </Terminal>
        <BorderBeam size={120} duration={9} colorFrom="var(--brand)" colorTo="var(--brand-2)" />
      </div>
    </div>
  );
}
