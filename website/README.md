# LendCompute website

The landing page for LendCompute: Next.js 16, Tailwind CSS 4, shadcn/ui, Magic UI and Aceternity UI.
It builds to a fully static site (`out/`), so any static host can serve it for free.

## Develop

```sh
npm install
npm run dev        # http://localhost:3000
npm run lint
npm run build      # static site in out/
```

## Deploy

**Vercel (easiest):** import the GitHub repo at https://vercel.com/new, set **Root Directory** to `website`, and
deploy. Every push to `main` redeploys. The site URL is picked up automatically for link previews.

**Netlify / Cloudflare Pages:** base directory `website`, build command `npm run build`, publish directory
`website/out`. Set `SITE_URL=https://your-domain` so link previews use absolute URLs.

**GitHub Pages:** build with the repo name as base path, then publish `out/`:

```sh
SITE_URL=https://<user>.github.io/LendCompute NEXT_BASE_PATH=/LendCompute npm run build
```

## Edit

- Text and links: `src/components/site/*.tsx`. The GitHub URL lives in `src/lib/site.ts`.
- Colours and fonts: `src/app/globals.css`. SF Pro is used on Apple devices through the system font stack
  (Apple's licence doesn't allow hosting it as a web font); Inter is the fallback elsewhere.
- Library components (`src/components/ui/`) come from the shadcn, Magic UI and Aceternity registries and
  can be edited freely.
