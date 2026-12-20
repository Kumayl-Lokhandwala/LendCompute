import { ImageResponse } from "next/og";

// Generated once at build time, used for link previews. Static export needs this marked static explicitly.
export const dynamic = "force-static";
export const alt = "MeshCompute: your friends' idle laptops are your compute cluster";
export const size = { width: 1200, height: 630 };
export const contentType = "image/png";

export default function OpengraphImage() {
  return new ImageResponse(
    (
      <div
        style={{
          width: "100%",
          height: "100%",
          display: "flex",
          flexDirection: "column",
          justifyContent: "space-between",
          padding: "72px 80px",
          background: "radial-gradient(ellipse 80% 70% at 50% -10%, #1d2a44 0%, #0b0c10 60%)",
          color: "#f4f5f8",
          fontFamily: "sans-serif",
        }}
      >
        <div style={{ display: "flex", alignItems: "center", gap: 18 }}>
          <svg width="56" height="56" viewBox="0 0 32 32" fill="none">
            <rect width="32" height="32" rx="9" fill="#ffffff10" />
            <path d="M10 21.5 16 9.5l6 12M10 21.5h12" stroke="#7dd3fc" strokeWidth="1.8" strokeLinecap="round" />
            <circle cx="16" cy="9.5" r="2.8" fill="#67e8f9" />
            <circle cx="10" cy="21.5" r="2.8" fill="#93c5fd" />
            <circle cx="22" cy="21.5" r="2.8" fill="#a78bfa" />
          </svg>
          <span style={{ fontSize: 34, fontWeight: 600, letterSpacing: -0.5 }}>MeshCompute</span>
        </div>
        <div style={{ display: "flex", flexDirection: "column", gap: 24 }}>
          <div style={{ fontSize: 76, fontWeight: 700, letterSpacing: -3, lineHeight: 1.02, maxWidth: 980 }}>
            Your friends&apos; idle laptops are your compute cluster.
          </div>
          <div style={{ fontSize: 30, color: "#a3a8b8" }}>Private over Tailscale · Docker or Podman · Lent only while idle</div>
        </div>
        <div style={{ display: "flex", height: 6, width: 260, borderRadius: 6, background: "linear-gradient(90deg, #67e8f9, #a78bfa)" }} />
      </div>
    ),
    size,
  );
}
