import { CloudOff, Laptop, ShieldAlert } from "lucide-react";

import { SectionHeading } from "@/components/site/section-heading";

const problems = [
  {
    icon: CloudOff,
    title: "Cloud compute bills add up",
    body: "Renting CPUs by the hour for experiments, sweeps and side projects gets expensive fast, especially when most runs are just tries.",
  },
  {
    icon: Laptop,
    title: "Good machines sit idle",
    body: "Your friends own fast laptops that spend nights, lectures and lunch breaks doing nothing. That's compute already paid for.",
  },
  {
    icon: ShieldAlert,
    title: "Sharing machines is risky",
    body: "Opening ports, swapping SSH keys and running someone else's code on your laptop is how people get burned. So nobody shares.",
  },
];

export function Problem() {
  return (
    <section className="relative py-20 sm:py-28">
      <div className="mx-auto max-w-6xl px-6">
        <SectionHeading
          eyebrow="The problem"
          title={
            <>
              Compute is everywhere. <span className="text-muted-foreground">Access isn&apos;t.</span>
            </>
          }
          description="There are idle CPUs all around you. What's missing is a way to borrow them that's simple for you and safe for the people lending."
        />
        <div className="mt-16 grid gap-4 md:grid-cols-3">
          {problems.map(({ icon: Icon, title, body }) => (
            <div key={title} className="rounded-2xl border bg-card/50 p-7 transition-colors hover:bg-card/80">
              <div className="mb-5 flex size-11 items-center justify-center rounded-xl border bg-foreground/[0.04]">
                <Icon className="size-5 text-muted-foreground" strokeWidth={1.7} />
              </div>
              <h3 className="text-lg font-semibold tracking-tight">{title}</h3>
              <p className="mt-2 leading-relaxed text-muted-foreground">{body}</p>
            </div>
          ))}
        </div>
        <p className="mx-auto mt-14 max-w-3xl text-center text-xl leading-relaxed tracking-tight text-balance sm:text-2xl">
          LendCompute turns a few trusted friends into a <span className="text-gradient font-semibold">private compute pool</span>
          : no open ports, no SSH, and every machine&apos;s owner stays in charge.
        </p>
      </div>
    </section>
  );
}
