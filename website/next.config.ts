import type { NextConfig } from "next";

// A fully static site: `npm run build` writes plain HTML/CSS/JS to `out/`, which any static host can serve
// (Vercel, Netlify, Cloudflare Pages, GitHub Pages). Static export does not support Cache Components or
// Partial Prefetching, so they stay off.
const nextConfig: NextConfig = {
  output: "export",
  images: { unoptimized: true },
  // For GitHub Pages project sites (served under /<repo>), build with NEXT_BASE_PATH=/<repo>.
  basePath: process.env.NEXT_BASE_PATH || undefined,
  turbopack: {
    rules: {
      "*.css": {
        loaders: ["@tailwindcss/turbopack"],
        as: "*.css",
      },
    },
  },
};

export default nextConfig;
