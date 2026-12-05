import type { NextConfig } from "next";

// Local: http://localhost:8000. Cloud blueprints may pass a bare "host:port" (private network) or "host" (public).
const raw = (process.env.KIRO_API_ORIGIN ?? "http://localhost:8000").replace(/\/$/, "");
const API = raw.includes("://") ? raw : /:\d+$/.test(raw) ? `http://${raw}` : `https://${raw}`;

const nextConfig: NextConfig = {
  reactStrictMode: true,
  // Lets several dev servers / builds run side by side (e.g. NEXT_DIST_DIR=.next-3010).
  distDir: process.env.NEXT_DIST_DIR || ".next",
  devIndicators: false,
  // Same-origin API proxy so the HttpOnly session cookie works. The WebSocket goes direct (ticket flow).
  async rewrites() {
    return [{ source: "/api/:path*", destination: `${API}/:path*` }];
  },
  transpilePackages: ["@kiro/contracts"],
};

export default nextConfig;
