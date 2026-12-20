import { ArrowRight } from "lucide-react";

import { GithubIcon } from "@/components/site/icons";
import { BorderBeam } from "@/components/ui/border-beam";
import { Button } from "@/components/ui/button";
import { DotPattern } from "@/components/ui/dot-pattern";
import { site } from "@/lib/site";

export function Cta() {
  return (
    <section className="py-20 sm:py-28">
      <div className="mx-auto max-w-6xl px-6">
        <div className="relative isolate overflow-hidden rounded-[2rem] border bg-gradient-to-b from-card to-background px-6 py-20 text-center sm:px-16">
          <DotPattern
            width={20}
            height={20}
            cr={1}
            className="-z-10 text-foreground/[0.08] [mask-image:radial-gradient(ellipse_60%_70%_at_50%_0%,black,transparent)]"
          />
          <div className="absolute inset-x-0 -top-24 -z-10 mx-auto h-64 max-w-xl rounded-full bg-gradient-to-r from-brand/30 to-brand-2/30 blur-3xl" />
          <h2 className="mx-auto max-w-2xl text-4xl font-semibold tracking-[-0.04em] text-balance sm:text-6xl">
            Start your mesh <span className="text-gradient">tonight</span>.
          </h2>
          <p className="mx-auto mt-5 max-w-xl text-lg text-muted-foreground">
            Two friends, two laptops and fifteen minutes. Your next experiment runs while they sleep.
          </p>
          <div className="mt-10 flex flex-col items-center justify-center gap-3 sm:flex-row">
            <Button asChild size="lg" className="h-12 rounded-xl px-6 text-[15px]">
              <a href="#get-started">
                Get started <ArrowRight />
              </a>
            </Button>
            <Button asChild size="lg" variant="outline" className="h-12 rounded-xl px-6 text-[15px]">
              <a href={site.github} target="_blank" rel="noreferrer">
                <GithubIcon className="size-4" /> Star on GitHub
              </a>
            </Button>
          </div>
          <BorderBeam size={180} duration={12} colorFrom="var(--brand)" colorTo="var(--brand-2)" />
        </div>
      </div>
    </section>
  );
}
