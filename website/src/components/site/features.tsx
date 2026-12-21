import { Activity, Boxes, Gauge, GitFork, LayoutDashboard, RotateCcw, Split } from "lucide-react";

import { SectionHeading } from "@/components/site/section-heading";
import { GlowingEffect } from "@/components/ui/glowing-effect";
import { cn } from "@/lib/utils";

function Card({ className, children }: { className?: string; children: React.ReactNode }) {
  return (
    <div className={cn("relative rounded-3xl border p-1.5", className)}>
      <GlowingEffect spread={40} glow={false} disabled={false} proximity={64} inactiveZone={0.01} borderWidth={2} />
      <div className="relative flex h-full flex-col overflow-hidden rounded-[1.25rem] border bg-card/60 p-7">{children}</div>
    </div>
  );
}

function CardTitle({ icon: Icon, title, body }: { icon: React.ElementType; title: string; body: string }) {
  return (
    <div>
      <div className="mb-4 flex size-10 items-center justify-center rounded-xl border bg-foreground/[0.04]">
        <Icon className="size-5 text-brand" strokeWidth={1.7} />
      </div>
      <h3 className="text-lg font-semibold tracking-tight">{title}</h3>
      <p className="mt-2 leading-relaxed text-muted-foreground">{body}</p>
    </div>
  );
}

const hours = [2, 1, 1, 0, 0, 0, 1, 3, 5, 4, 2, 6, 3, 2, 4, 6, 5, 3, 2, 1, 3, 4, 2, 1];

export function Features() {
  return (
    <section id="features" className="relative py-20 sm:py-28">
      <div className="mx-auto max-w-6xl px-6">
        <SectionHeading
          eyebrow="Features"
          title="Built for borrowed machines"
          description="Lenders keep full control of their laptops. You get a cluster that survives people closing their lids."
        />
        <div className="mt-16 grid gap-4 lg:grid-cols-6">
          <Card className="lg:col-span-4">
            <div className="grid h-full gap-8 sm:grid-cols-2">
              <CardTitle
                icon={Activity}
                title="Shares only when idle"
                body="Each owner decides: how many cores and how much RAM, after how many idle minutes, only on AC power, only during certain hours. Touch the keyboard and the machine is yours again."
              />
              <div className="flex flex-col justify-end gap-3">
                <div className="flex h-28 items-end gap-1">
                  {hours.map((level, hour) => {
                    const idle = level <= 1;
                    return (
                      <div
                        key={hour}
                        className={cn("flex-1 rounded-sm", idle ? "bg-gradient-to-t from-brand/40 to-brand" : "bg-foreground/10")}
                        style={{ height: `${idle ? 100 : 18 + level * 10}%` }}
                      />
                    );
                  })}
                </div>
                <div className="flex justify-between font-mono text-[11px] text-muted-foreground/70">
                  <span>00:00</span>
                  <span className="text-brand">■ lent while idle</span>
                  <span>23:59</span>
                </div>
              </div>
            </div>
          </Card>
          <Card className="lg:col-span-2">
            <CardTitle
              icon={RotateCcw}
              title="Checkpoint & resume"
              body="When the owner returns, the job gets 30 seconds to save. It picks up from that checkpoint on the next free machine."
            />
          </Card>
          <Card className="lg:col-span-2">
            <CardTitle
              icon={Split}
              title="Fan out with lc map"
              body="One job per input line, packed across every free machine. Results return in order as JSON lines, or from Python with LendCompute().map()."
            />
          </Card>
          <Card className="lg:col-span-2">
            <CardTitle icon={GitFork} title="Any language" body="Python, Node.js, Go, Rust, Java or C/C++. The CLI reads your command and each worker builds that toolchain on first use." />
            <pre className="dark mt-5 overflow-x-auto rounded-xl border bg-[oklch(0.15_0.007_265)] p-4 font-mono text-[12px] leading-6 text-foreground/85">
              <span className="text-brand">$</span> lc run ./api -- go test ./...{"\n"}
              <span className="text-muted-foreground">languages: Go (detected)</span>{"\n"}
              <span className="text-brand">$</span> lc run ./sim -- make run{"\n"}
              <span className="text-muted-foreground">languages: C/C++ (detected)</span>{"\n"}
            </pre>
          </Card>
          <Card className="lg:col-span-2">
            <CardTitle
              icon={LayoutDashboard}
              title="Terminal dashboard"
              body="Machines, jobs, live logs and the security log in one keyboard-driven view. Approve, cancel and download without leaving it."
            />
          </Card>
          <Card className="lg:col-span-3">
            <CardTitle
              icon={Boxes}
              title="Docker or Podman, your friends' pick"
              body="The agent finds whichever engine is running. Same isolation either way: no network, read-only filesystem, a non-root user, and CPU, memory, disk and time limits."
            />
          </Card>
          <Card className="lg:col-span-3">
            <CardTitle
              icon={Gauge}
              title="Packs work by real capacity"
              body="A machine runs as many jobs at once as fit in what its owner shares. Queued jobs tell you exactly why they're waiting, e.g. 'accepts jobs up to 3h'."
            />
          </Card>
        </div>
      </div>
    </section>
  );
}
