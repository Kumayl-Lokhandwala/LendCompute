import { NumberTicker } from "@/components/ui/number-ticker";

const stats = [
  { value: 7027200000, label: "Monte Carlo samples" },
  { value: 6, label: "cores borrowed" },
  { value: 10, label: "minutes, start to finish" },
  { value: 0, label: "ports opened on anyone's router" },
];

export function RealRun() {
  return (
    <section aria-label="A real test run" className="py-10">
      <div className="mx-auto max-w-6xl px-6">
        <div className="rounded-3xl border bg-gradient-to-b from-foreground/[0.04] to-transparent px-6 py-10 sm:px-10">
          <p className="mb-8 text-center text-xs tracking-[0.18em] text-muted-foreground/70 uppercase">
            From a real test run: one job on a lent laptop
          </p>
          <dl className="grid grid-cols-2 gap-8 lg:grid-cols-4">
            {stats.map((stat) => (
              <div key={stat.label} className="flex flex-col-reverse text-center">
                {/* Label first for valid <dl> markup; flex-col-reverse shows the number on top. */}
                <dt className="mt-2 text-sm text-muted-foreground">{stat.label}</dt>
                <dd className="text-3xl font-semibold tabular-nums sm:text-4xl">
                  <span className="sr-only">{stat.value.toLocaleString("en-US")}</span>
                  <span aria-hidden>
                    {stat.value === 0 ? "0" : <NumberTicker value={stat.value} className="tracking-[-0.03em] text-foreground" />}
                  </span>
                </dd>
              </div>
            ))}
          </dl>
        </div>
      </div>
    </section>
  );
}
