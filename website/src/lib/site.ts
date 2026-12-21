export const site = {
  name: "LendCompute",
  tagline: "Your friends' idle laptops, as your compute cluster.",
  description:
    "LendCompute is an open-source tool that lets friends lend their idle laptops to run your scripts, sweeps and training jobs: privately over Tailscale, sandboxed in Docker or Podman, and only while they're away.",
  github: "https://github.com/Kumayl-Lokhandwala/LendCompute",
  url:
    process.env.SITE_URL ??
    (process.env.VERCEL_PROJECT_PRODUCTION_URL
      ? `https://${process.env.VERCEL_PROJECT_PRODUCTION_URL}`
      : "http://localhost:3000"),
};

export const githubFile = (path: string) => `${site.github}/blob/main/${path}`;
