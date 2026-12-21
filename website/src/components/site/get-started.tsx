"use client";

import { ArrowUpRight, Laptop, TerminalSquare } from "lucide-react";
import { useState } from "react";

import { CodeBlock } from "@/components/site/code-block";
import { SectionHeading } from "@/components/site/section-heading";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { githubFile, site } from "@/lib/site";
import { cn } from "@/lib/utils";

type Os = "unix" | "windows";

const script = (os: Os, name: string) =>
  os === "unix" ? `./scripts/${name}.sh` : `powershell -ExecutionPolicy Bypass -File scripts\\${name}.ps1`;

const clone = `git clone ${site.github}.git\ncd MeshCompute`;

function Step({ n, title, children }: { n: number; title: string; children: React.ReactNode }) {
  return (
    <li className="relative grid gap-4 pb-10 pl-12 last:pb-0">
      <span className="absolute top-0 left-0 flex size-8 items-center justify-center rounded-full border bg-card font-mono text-xs text-brand">
        {n}
      </span>
      <span className="absolute top-9 bottom-1 left-4 w-px bg-gradient-to-b from-border to-transparent" />
      <h4 className="pt-1 font-semibold tracking-tight">{title}</h4>
      {children}
    </li>
  );
}

function Prereqs({ items }: { items: { label: string; href: string }[] }) {
  return (
    <div className="flex flex-wrap gap-2">
      {items.map((item) => (
        <a
          key={item.label}
          href={item.href}
          target="_blank"
          rel="noreferrer"
          className="inline-flex items-center gap-1 rounded-full border bg-foreground/[0.03] px-3 py-1 text-sm text-muted-foreground transition hover:border-foreground/20 hover:text-foreground"
        >
          {item.label}
          <ArrowUpRight className="size-3.5" />
        </a>
      ))}
    </div>
  );
}

const tailscale = { label: "Tailscale", href: "https://tailscale.com/download" };
const uv = { label: "uv", href: "https://docs.astral.sh/uv/getting-started/installation/" };

export function GetStarted() {
  const [os, setOs] = useState<Os>("unix");

  return (
    <section id="get-started" className="relative py-20 sm:py-28">
      <div className="mx-auto max-w-4xl px-6">
        <SectionHeading
          eyebrow="Get started"
          title="Up and running in about fifteen minutes"
          description="One person runs the coordinator and sends jobs. Everyone else just lends their laptop. Pick your role."
        />

        <div className="mt-10 flex justify-center">
          <div role="radiogroup" aria-label="Operating system" className="inline-flex rounded-full border bg-card/60 p-1 text-sm">
            {(
              [
                ["unix", "macOS / Linux"],
                ["windows", "Windows"],
              ] as const
            ).map(([value, label]) => (
              <button
                key={value}
                type="button"
                role="radio"
                aria-checked={os === value}
                onClick={() => setOs(value)}
                className={cn(
                  "cursor-pointer rounded-full px-4 py-1.5 transition",
                  os === value ? "bg-foreground text-background" : "text-muted-foreground hover:text-foreground",
                )}
              >
                {label}
              </button>
            ))}
          </div>
        </div>

        <Tabs defaultValue="admin" className="mt-8 gap-8">
          <TabsList className="mx-auto h-12 w-full max-w-md rounded-xl border bg-foreground/[0.06] p-1 dark:bg-card/60">
            <TabsTrigger value="admin" className="h-full cursor-pointer rounded-lg data-[state=active]:bg-card data-[state=active]:shadow-sm data-[state=active]:ring-1 data-[state=active]:ring-border dark:data-[state=active]:bg-input/30 dark:data-[state=active]:ring-0">
              <TerminalSquare /> I send the jobs
            </TabsTrigger>
            <TabsTrigger value="friend" className="h-full cursor-pointer rounded-lg data-[state=active]:bg-card data-[state=active]:shadow-sm data-[state=active]:ring-1 data-[state=active]:ring-border dark:data-[state=active]:bg-input/30 dark:data-[state=active]:ring-0">
              <Laptop /> I lend my laptop
            </TabsTrigger>
          </TabsList>

          <TabsContent value="admin" className="rounded-3xl border bg-card/30 p-6 sm:p-10">
            <ol>
              <Step n={1} title="Install the prerequisites">
                <Prereqs items={[tailscale, uv]} />
                <p className="text-sm text-muted-foreground">
                  In the Tailscale admin console, open <span className="text-foreground">DNS</span> and turn on MagicDNS and HTTPS
                  Certificates.
                </p>
              </Step>
              <Step n={2} title="Clone and set up the coordinator">
                <CodeBlock code={`${clone}\n${script(os, "setup-coordinator")}`} />
                <p className="text-sm text-muted-foreground">
                  Generates your tokens and publishes the coordinator privately at{" "}
                  <span className="font-mono text-foreground/80">https://&lt;machine&gt;.&lt;tailnet&gt;.ts.net</span>.
                </p>
              </Step>
              <Step n={3} title="Start it">
                <CodeBlock code={`${script(os, "start-coordinator")}\n# later: ${script(os, "stop-coordinator")}`} />
              </Step>
              <Step n={4} title="Invite friends, then approve them">
                <p className="text-sm text-muted-foreground">
                  Share your machine from the Tailscale admin console and send each friend the URL and join token privately.
                  When their worker shows a pairing code, approve it:
                </p>
                <CodeBlock code={"uv run mesh dashboard\n# select the machine, press a, type their pairing code"} />
              </Step>
              <Step n={5} title="Send your first job">
                <CodeBlock code={"uv run mesh run examples/hello/hello.py\nuv run mesh run ./your-project -- node app.js"} />
              </Step>
            </ol>
          </TabsContent>

          <TabsContent value="friend" className="rounded-3xl border bg-card/30 p-6 sm:p-10">
            <ol>
              <Step n={1} title="Install the prerequisites">
                <Prereqs
                  items={[
                    tailscale,
                    { label: "Docker Desktop", href: "https://www.docker.com/products/docker-desktop/" },
                    { label: "or Podman", href: "https://podman-desktop.io/" },
                    uv,
                  ]}
                />
                <p className="text-sm text-muted-foreground">Sign in to Tailscale and accept the share invite you received.</p>
              </Step>
              <Step n={2} title="Clone and set up your worker">
                <CodeBlock code={`${clone}\n${script(os, "setup-worker")}`} />
                <p className="text-sm text-muted-foreground">
                  Paste the URL and join token, then choose what to share: cores, memory, idle minutes, plugged-in only, and the
                  longest job you&apos;ll accept.
                </p>
              </Step>
              <Step n={3} title="Start sharing">
                <CodeBlock code={script(os, "start-worker")} />
                <p className="text-sm text-muted-foreground">
                  It prints a pairing code like <span className="font-mono text-foreground/80">4F5F-C331</span>. Read it to whoever
                  invited you.
                </p>
              </Step>
              <Step n={4} title="Take your laptop back any time">
                <CodeBlock code={`uv run mesh-agent pause\nuv run mesh-agent resume\n${script(os, "stop-worker")}`} />
                <p className="text-sm text-muted-foreground">
                  Or just use it: running jobs checkpoint and move elsewhere. Stopping the worker hands them back the same way.
                </p>
              </Step>
            </ol>
          </TabsContent>
        </Tabs>

        <p className="mt-8 text-center text-sm text-muted-foreground">
          The full walkthrough is in{" "}
          <a href={githubFile("docs/SETUP.md")} target="_blank" rel="noreferrer" className="text-brand hover:underline">
            docs/SETUP.md
          </a>
          , and fixes for common problems in{" "}
          <a href={githubFile("docs/TROUBLESHOOTING.md")} target="_blank" rel="noreferrer" className="text-brand hover:underline">
            docs/TROUBLESHOOTING.md
          </a>
          .
        </p>
      </div>
    </section>
  );
}
