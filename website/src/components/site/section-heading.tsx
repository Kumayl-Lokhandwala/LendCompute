import { cn } from "@/lib/utils";

export function SectionHeading({
  eyebrow,
  title,
  description,
  className,
  align = "center",
}: {
  eyebrow: string;
  title: React.ReactNode;
  description?: React.ReactNode;
  className?: string;
  align?: "center" | "left";
}) {
  return (
    <div className={cn("flex flex-col gap-4", align === "center" && "mx-auto items-center text-center", className)}>
      <span className="inline-flex items-center gap-2 text-xs font-medium tracking-[0.18em] text-brand uppercase">
        <span className="h-px w-6 bg-gradient-to-r from-transparent to-brand/70" />
        {eyebrow}
      </span>
      <h2 className="max-w-3xl text-3xl font-semibold tracking-[-0.035em] text-balance sm:text-5xl sm:leading-[1.05]">
        {title}
      </h2>
      {description && (
        <p className="max-w-2xl text-base leading-relaxed text-pretty text-muted-foreground sm:text-lg">{description}</p>
      )}
    </div>
  );
}
