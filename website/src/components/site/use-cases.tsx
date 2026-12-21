import { Brain, Code2, Dices, Layers, SlidersHorizontal } from "lucide-react";

import { CodeBlock } from "@/components/site/code-block";
import { SectionHeading } from "@/components/site/section-heading";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";

const cases = [
  {
    id: "training",
    icon: Brain,
    label: "Train models",
    title: "Train small models on someone else's CPU",
    body: "Character-level GPTs, classic ML, fine-tuning small checkpoints. Packages install once per machine in a cached setup step, and checkpoints carry a run across owners coming and going.",
    points: ["CPU-only PyTorch installed once, then reused", "Checkpoints every N steps and on interruption", "Model, samples and metrics downloaded to you"],
    file: "mesh.toml",
    shell: false,
    code: `name = "tiny-llm"
command = ["python", "train.py", "--steps", "2000"]
cpus = 6
memory = "2GiB"
timeout = "2h"
# installed once per machine, then cached
requirements = "requirements.txt"
setup = ["python", "prepare.py"]`,
  },
  {
    id: "sweeps",
    icon: SlidersHorizontal,
    label: "Hyperparameter sweeps",
    title: "Try fifty configs at once instead of one at a time",
    body: "Put one config per line and MeshCompute packs the jobs onto every free machine, whatever the sweep is written in. Results come back in input order as JSON lines.",
    points: ["One job per input line", "Spread across all idle machines", "results.jsonl in input order"],
    file: "terminal",
    shell: true,
    code: `# grid.jsonl: {"lr": 0.1, "depth": 4} … one config per line
mesh map ./tuner --inputs grid.jsonl --cpus 2 -- cargo run --release`,
  },
  {
    id: "batch",
    icon: Layers,
    label: "Batch processing",
    title: "Chew through a pile of files in parallel",
    body: "Ship the project with its data, give every job a shard, and collect the outputs. Anything a job writes to $MESH_OUTPUT_DIR comes home.",
    points: ["Bundles up to 512 MiB, deduplicated", "Each job reads its shard from $MESH_INPUT", "Outputs downloaded automatically"],
    file: "terminal",
    shell: true,
    code: `# files.txt: one file name per line
mesh map ./thumbnails --inputs files.txt -- node resize.js`,
  },
  {
    id: "simulations",
    icon: Dices,
    label: "Simulations",
    title: "Monte Carlo, agent-based models, solvers",
    body: "CPU-heavy, embarrassingly parallel work is the sweet spot. Each job uses every core it's granted through $MESH_CPUS.",
    points: ["OpenMP thread counts set for you", "Fixed time or fixed work", "Resumes from checkpoints if interrupted"],
    file: "terminal",
    shell: true,
    code: `mesh run ./nbody -- make run      # C++, compiled on the worker
mesh run examples/ten-minute      # Python, 10 minutes on 6 cores
# done: pi ≈ 3.14159436 from 7,027,200,000 samples`,
  },
  {
    id: "anything",
    icon: Code2,
    label: "Any language",
    title: "Seven languages, built on demand",
    body: "Workers start small and build a toolchain the first time a job needs it: Python, Node.js, C, C++, Go, Rust or Java. The CLI works out which ones from your command.",
    points: ["Python 3.12 · Node.js · Go · Rust · Java 21", "gcc, g++ and make for C and C++", "Owners choose what their machine builds"],
    file: "terminal",
    shell: true,
    code: `mesh run ./sim -- make run
mesh run ./engine -- cargo run --release
mesh run ./service -- go test ./...
mesh run ./bench -- node bench.js`,
  },
];

export function UseCases() {
  return (
    <section id="use-cases" className="relative py-20 sm:py-28">
      <div className="mx-auto max-w-6xl px-6">
        <SectionHeading
          eyebrow="Use cases"
          title="What people send to the mesh"
          description="If it runs on a CPU and finishes in hours, not weeks, it's a good fit."
        />
        <Tabs defaultValue="training" className="mt-14 gap-8">
          <div className="-mx-6 overflow-x-auto px-6 pb-1 sm:mx-auto">
            <TabsList className="h-11 rounded-xl border bg-foreground/[0.06] p-1 dark:bg-card/60">
              {cases.map(({ id, icon: Icon, label }) => (
                <TabsTrigger key={id} value={id} className="h-full cursor-pointer rounded-lg px-4 data-[state=active]:bg-card data-[state=active]:shadow-sm data-[state=active]:ring-1 data-[state=active]:ring-border dark:data-[state=active]:bg-input/30 dark:data-[state=active]:ring-0">
                  <Icon />
                  {label}
                </TabsTrigger>
              ))}
            </TabsList>
          </div>
          {cases.map((item) => (
            <TabsContent key={item.id} value={item.id} className="animate-in fade-in-50 duration-300">
              <div className="grid items-start gap-8 rounded-3xl border bg-card/40 p-6 sm:p-10 lg:grid-cols-2">
                <div>
                  <h3 className="text-2xl font-semibold tracking-tight text-balance">{item.title}</h3>
                  <p className="mt-3 leading-relaxed text-muted-foreground">{item.body}</p>
                  <ul className="mt-6 space-y-2.5">
                    {item.points.map((point) => (
                      <li key={point} className="flex items-center gap-3 text-sm">
                        <span className="size-1.5 rounded-full bg-brand" />
                        <span className="font-mono text-[13px] text-foreground/85">{point}</span>
                      </li>
                    ))}
                  </ul>
                </div>
                <CodeBlock title={item.file} code={item.code} shell={item.shell} />
              </div>
            </TabsContent>
          ))}
        </Tabs>
      </div>
    </section>
  );
}
