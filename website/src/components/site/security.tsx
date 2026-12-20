import { ArrowUpRight, FileLock2, Fingerprint, Gauge, KeyRound, Lock, NetworkIcon, ScrollText, ShieldOff, WifiOff } from "lucide-react";

import { SectionHeading } from "@/components/site/section-heading";
import { githubFile } from "@/lib/site";

const layers = [
  { icon: NetworkIcon, title: "Private by default", body: "The coordinator listens only on localhost and is published inside your tailnet. Friends can reach that one machine and nothing else." },
  { icon: Fingerprint, title: "Pairing-code approval", body: "A machine joins only after you type the code shown on its screen. The coordinator checks it and never displays it." },
  { icon: KeyRound, title: "Per-machine secrets", body: "Every worker gets its own credential, stored hashed. Revoke one and it's locked out on its next request." },
  { icon: WifiOff, title: "No network for jobs", body: "Jobs run with networking disabled. Only an optional setup step, which each owner must allow, can download packages." },
  { icon: Lock, title: "Locked-down containers", body: "Read-only filesystem, every Linux capability dropped, a non-root user, no privilege escalation." },
  { icon: Gauge, title: "Hard limits", body: "CPU, memory, process count, disk, log size and wall-clock time are capped by both you and the owner." },
  { icon: FileLock2, title: "Secrets stay home", body: ".env files, keys, .ssh and cloud credentials are never bundled. Add your own rules in .meshignore." },
  { icon: ShieldOff, title: "Results are data", body: "Return values travel as JSON, never pickles, and archives are unpacked defensively, so a bad worker can't run code on you." },
  { icon: ScrollText, title: "Audit log", body: "Enrollments, approvals, submissions and failed logins are recorded and visible in the dashboard." },
];

export function Security() {
  return (
    <section id="security" className="relative py-20 sm:py-28">
      <div className="pointer-events-none absolute inset-x-0 top-1/3 -z-10 h-96 bg-[radial-gradient(ellipse_at_center,var(--glow),transparent_65%)]" />
      <div className="mx-auto max-w-6xl px-6">
        <div className="grid gap-14 lg:grid-cols-[1fr_1.6fr]">
          <div className="lg:sticky lg:top-28 lg:self-start">
            <SectionHeading
              align="left"
              eyebrow="Security"
              title="Safe to lend. Safe to borrow."
              description="Lending your laptop should never mean trusting the internet. MeshCompute layers network privacy, explicit consent and container isolation, and only you can submit work."
            />
            <a
              href={githubFile("docs/REMOTE_ACCESS_PLAN.md")}
              target="_blank"
              rel="noreferrer"
              className="mt-8 inline-flex items-center gap-1.5 text-sm font-medium text-brand hover:underline"
            >
              Read the threat model <ArrowUpRight className="size-4" />
            </a>
            <p className="mt-8 rounded-2xl border bg-card/40 p-5 text-sm leading-relaxed text-muted-foreground">
              <span className="font-medium text-foreground">Honest note:</span> containers reduce risk but aren&apos;t a
              perfect wall. MeshCompute is built for groups of friends who trust each other, not anonymous strangers.
            </p>
          </div>
          <div className="grid gap-px overflow-hidden rounded-3xl border bg-border sm:grid-cols-2">
            {layers.map(({ icon: Icon, title, body }) => (
              <div key={title} className="bg-background p-7 transition-colors hover:bg-card/60">
                <Icon className="mb-4 size-5 text-brand" strokeWidth={1.7} />
                <h3 className="font-semibold tracking-tight">{title}</h3>
                <p className="mt-2 text-sm leading-relaxed text-muted-foreground">{body}</p>
              </div>
            ))}
            <div className="hidden flex-col justify-center gap-2 bg-background p-7 sm:flex">
              <span className="text-xs tracking-[0.16em] text-muted-foreground/60 uppercase">Every job runs with</span>
              {["--network=none", "--read-only", "--cap-drop=ALL", "--user=10001"].map((flag) => (
                <code key={flag} className="w-fit rounded-md border bg-foreground/[0.03] px-2 py-1 font-mono text-xs text-foreground/80">
                  {flag}
                </code>
              ))}
            </div>
          </div>
        </div>
      </div>
    </section>
  );
}
