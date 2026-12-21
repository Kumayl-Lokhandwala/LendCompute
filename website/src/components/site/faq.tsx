import { SectionHeading } from "@/components/site/section-heading";
import { Accordion, AccordionContent, AccordionItem, AccordionTrigger } from "@/components/ui/accordion";

const faqs = [
  {
    q: "Is MeshCompute free?",
    a: "Yes. MeshCompute is open source under the MIT license, so you can use, change and share it. Networking runs on Tailscale's free Personal plan, which covers non-commercial use. Podman is free, and Docker Desktop is free for personal use.",
  },
  {
    q: "Do I need to open ports or have a public IP?",
    a: "No. Workers only make outbound connections to your coordinator over Tailscale. Nothing listens on the public internet and nobody touches their router.",
  },
  {
    q: "What happens when I come back to my laptop?",
    a: "The agent notices you're active (or plugged out, or outside your sharing hours) and asks running jobs to stop. Each job gets 30 seconds to save a checkpoint, then resumes on the next free machine. Being interrupted doesn't count as a failure.",
  },
  {
    q: "Can one training run use several laptops at once?",
    a: "No, and that's deliberate. Syncing a model across laptops over Wi-Fi is slower than computing on one machine. Each run uses one machine; sweeps and batches fan out across all of them.",
  },
  {
    q: "Does it use GPUs?",
    a: "Not today. Jobs run on CPUs. That suits small models, fine-tuning small checkpoints, classic ML, simulations and data processing. (Containers on macOS can't reach the Apple GPU anyway.)",
  },
  {
    q: "Who can send jobs to my laptop?",
    a: "Only the person running the coordinator, with their admin token. Friends lend compute but can't run code on each other's machines, and you approve every machine individually.",
  },
  {
    q: "Is it safe to lend my machine?",
    a: "Jobs run in a locked-down container with no network, a read-only filesystem, no capabilities, a non-root user and strict limits, and you choose exactly how much to share. Containers reduce risk but aren't a perfect boundary, so lend to people you trust.",
  },
  {
    q: "Which languages can I run?",
    a: "Yes: Python, Node.js, C, C++, Go, Rust and Java. A job can be any command (make && ./sim, cargo run --release, go run ., java Main), and mesh run detects the languages it needs. Each worker builds that toolchain the first time a job asks for it, then reuses it. Jobs have no internet while they run, so dependencies from requirements.txt, package.json, go.mod and Cargo.toml are installed once per machine in a setup step and cached.",
  },
  {
    q: "Which operating systems work?",
    a: "macOS, Linux and Windows. On Windows, Docker and Podman use WSL 2. For the fastest package installs, run the worker from inside WSL (Ubuntu).",
  },
];

export function Faq() {
  return (
    <section id="faq" className="relative py-20 sm:py-28">
      <div className="mx-auto max-w-3xl px-6">
        <SectionHeading eyebrow="FAQ" title="Questions, answered honestly" />
        <Accordion type="single" collapsible className="mt-12 rounded-3xl border bg-card/30 px-6 sm:px-8">
          {faqs.map((item, index) => (
            <AccordionItem key={item.q} value={`item-${index}`}>
              <AccordionTrigger className="cursor-pointer py-5 text-left text-base font-medium hover:no-underline">
                {item.q}
              </AccordionTrigger>
              <AccordionContent className="pb-5 text-[15px] leading-relaxed text-muted-foreground">{item.a}</AccordionContent>
            </AccordionItem>
          ))}
        </Accordion>
      </div>
    </section>
  );
}
