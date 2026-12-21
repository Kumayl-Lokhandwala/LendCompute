import type { Metadata, Viewport } from "next";
import { Geist_Mono, Inter } from "next/font/google";

import { ThemeProvider } from "@/components/site/theme";
import { site } from "@/lib/site";

import "./globals.css";

// SF Pro comes from the operating system on Apple devices (see --font-sans in globals.css);
// Inter, its closest open-source match, is the fallback everywhere else.
const inter = Inter({ variable: "--font-inter", subsets: ["latin"], display: "swap" });
const geistMono = Geist_Mono({ variable: "--font-geist-mono", subsets: ["latin"], display: "swap" });

export const metadata: Metadata = {
  metadataBase: new URL(site.url),
  title: {
    default: `${site.name}: borrow your friends' idle compute`,
    template: `%s · ${site.name}`,
  },
  description: site.description,
  keywords: ["open source", "distributed computing", "idle compute", "Tailscale", "Docker", "Podman", "Python", "Node.js", "Go", "Rust", "Java", "C++", "machine learning"],
  openGraph: {
    type: "website",
    title: `${site.name}: borrow your friends' idle compute`,
    description: site.description,
    siteName: site.name,
  },
  twitter: {
    card: "summary_large_image",
    title: `${site.name}: borrow your friends' idle compute`,
    description: site.description,
  },
};

export const viewport: Viewport = {
  themeColor: [
    { media: "(prefers-color-scheme: light)", color: "#fafafc" },
    { media: "(prefers-color-scheme: dark)", color: "#0b0c10" },
  ],
  colorScheme: "light dark",
};

export default function RootLayout({ children }: LayoutProps<"/">) {
  return (
    // next-themes sets the theme class on <html> before first paint, so React must not warn about it.
    <html lang="en" className={`${inter.variable} ${geistMono.variable}`} suppressHydrationWarning>
      <body className="min-h-dvh overflow-x-hidden">
        <ThemeProvider>{children}</ThemeProvider>
      </body>
    </html>
  );
}
