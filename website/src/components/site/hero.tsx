import { ArrowRight, Sparkles } from "lucide-react";

import { HeroTerminal } from "@/components/site/hero-terminal";
import { GithubIcon } from "@/components/site/icons";
import { AnimatedShinyText } from "@/components/ui/animated-shiny-text";
import { Button } from "@/components/ui/button";
import { DotPattern } from "@/components/ui/dot-pattern";
import { Spotlight } from "@/components/ui/spotlight-new";
import { site } from "@/lib/site";

export function Hero() {
  return (
    <section id="top" className="relative isolate overflow-hidden pt-32 pb-20 sm:pt-40 sm:pb-28">
      <div className="pointer-events-none absolute inset-0 -z-10">
        <Spotlight
          gradientFirst="radial-gradient(68.54% 68.72% at 55.02% 31.46%, var(--spot-1) 0, transparent 80%)"
          gradientSecond="radial-gradient(50% 50% at 50% 50%, var(--spot-2) 0, transparent 100%)"
          gradientThird="radial-gradient(50% 50% at 50% 50%, var(--spot-3) 0, transparent 100%)"
        />
        <DotPattern
          width={22}
          height={22}
          cr={1}
          className="text-foreground/[0.09] [mask-image:radial-gradient(ellipse_70%_55%_at_50%_30%,black,transparent)]"
        />
        <div className="absolute inset-x-0 top-0 h-px bg-gradient-to-r from-transparent via-foreground/15 to-transparent" />
      </div>

      <div className="mx-auto flex max-w-6xl flex-col items-center px-6 text-center">
        <a
          href={site.github}
          target="_blank"
          rel="noreferrer"
          className="group mb-8 rounded-full border bg-foreground/[0.03] text-sm backdrop-blur transition hover:border-foreground/20 hover:bg-foreground/[0.06]"
        >
          <AnimatedShinyText className="inline-flex items-center gap-2 px-4 py-1.5 text-muted-foreground transition group-hover:text-foreground">
            <Sparkles className="size-3.5 text-brand" />
            Free &amp; open source · MIT licensed
            <ArrowRight className="size-3.5 transition-transform group-hover:translate-x-0.5" />
          </AnimatedShinyText>
        </a>

        <h1 className="max-w-4xl text-5xl leading-[1.02] font-semibold tracking-[-0.045em] text-balance sm:text-7xl">
          Your friends&apos; idle laptops are your <span className="text-gradient">compute cluster</span>.
        </h1>
        <p className="mt-6 max-w-2xl text-lg leading-relaxed text-pretty text-muted-foreground sm:text-xl">
          MeshCompute sends your scripts, parameter sweeps and training runs to laptops your friends aren&apos;t
          using: privately over Tailscale, sandboxed in Docker or Podman, and handed back the moment they return.
        </p>

        <div className="mt-10 flex flex-col items-center gap-3 sm:flex-row">
          <Button asChild size="lg" className="h-12 rounded-xl px-6 text-[15px] shadow-[0_0_40px_-8px] shadow-brand/50">
            <a href="#get-started">
              Get started in 15 minutes
              <ArrowRight />
            </a>
          </Button>
          <Button asChild size="lg" variant="outline" className="h-12 rounded-xl px-6 text-[15px]">
            <a href={site.github} target="_blank" rel="noreferrer">
              <GithubIcon className="size-4" />
              View on GitHub
            </a>
          </Button>
        </div>
        <p className="mt-5 text-xs text-muted-foreground/70">macOS · Linux · Windows &nbsp;·&nbsp; Docker or Podman &nbsp;·&nbsp; Python, Node.js, Go, Rust, Java, C/C++</p>

        <HeroTerminal />
      </div>
    </section>
  );
}
