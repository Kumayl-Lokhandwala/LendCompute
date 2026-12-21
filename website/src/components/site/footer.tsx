import { GithubIcon } from "@/components/site/icons";
import { Logo } from "@/components/site/logo";
import { githubFile, site } from "@/lib/site";

const columns = [
  {
    title: "Product",
    links: [
      { label: "How it works", href: "#how-it-works" },
      { label: "Features", href: "#features" },
      { label: "Use cases", href: "#use-cases" },
      { label: "Security", href: "#security" },
    ],
  },
  {
    title: "Docs",
    links: [
      { label: "Documentation", href: githubFile("docs/README.md") },
      { label: "Setup guide", href: githubFile("docs/SETUP.md") },
      { label: "Troubleshooting", href: githubFile("docs/TROUBLESHOOTING.md") },
      { label: "Security", href: githubFile("docs/SECURITY.md") },
      { label: "MIT license", href: githubFile("LICENSE") },
      { label: "Examples", href: `${site.github}/tree/main/examples` },
    ],
  },
  {
    title: "Project",
    links: [
      { label: "GitHub", href: site.github },
      { label: "Issues", href: `${site.github}/issues` },
    ],
  },
];

export function Footer() {
  return (
    <footer className="border-t">
      <div className="mx-auto grid max-w-6xl gap-12 px-6 py-16 md:grid-cols-[1.4fr_repeat(3,1fr)]">
        <div className="max-w-xs">
          <Logo />
          <p className="mt-4 text-sm leading-relaxed text-muted-foreground">{site.tagline}</p>
          <a
            href={site.github}
            target="_blank"
            rel="noreferrer"
            aria-label="MeshCompute on GitHub"
            className="mt-6 inline-flex size-9 items-center justify-center rounded-lg border text-muted-foreground transition hover:text-foreground"
          >
            <GithubIcon className="size-4" />
          </a>
        </div>
        {columns.map((column) => (
          <div key={column.title}>
            <h3 className="text-sm font-medium">{column.title}</h3>
            <ul className="mt-4 space-y-3">
              {column.links.map((link) => {
                const external = link.href.startsWith("http");
                return (
                  <li key={link.label}>
                    <a
                      href={link.href}
                      {...(external ? { target: "_blank", rel: "noreferrer" } : {})}
                      className="text-sm text-muted-foreground transition hover:text-foreground"
                    >
                      {link.label}
                    </a>
                  </li>
                );
              })}
            </ul>
          </div>
        ))}
      </div>
      <div className="border-t">
        <div className="mx-auto flex max-w-6xl flex-col items-center justify-between gap-2 px-6 py-6 text-xs text-muted-foreground/70 sm:flex-row">
          <span>© {new Date().getFullYear()} MeshCompute · Open source under the MIT license</span>
          <span>Built for friends who share.</span>
        </div>
      </div>
    </footer>
  );
}
