import type { NextConfig } from "next";
import path from "node:path";

function apiOrigin() {
  const value = process.env.KIRO_API_ORIGIN ?? "http://localhost:8000";
  if (URL.canParse(value)) {
    const origin = new URL(value);
    if (["http:", "https:"].includes(origin.protocol) && !origin.hostname.includes("*") &&
        origin.origin === value.replace(/\/$/, "")) return origin.origin;
  }
  throw new Error("KIRO_API_ORIGIN must be an HTTP(S) origin without credentials, paths or query parameters.");
}

const api = apiOrigin();

const nextConfig: NextConfig = {
  reactStrictMode: true,
  poweredByHeader: false,
  output: process.env.NODE_ENV === "production" ? "standalone" : undefined,
  outputFileTracingRoot: path.join(__dirname, "../.."),
  distDir: process.env.NEXT_DIST_DIR || ".next",
  devIndicators: false,
  async headers() {
    return [{
      source: "/:path*",
      headers: [
        { key: "X-Content-Type-Options", value: "nosniff" },
        { key: "X-Frame-Options", value: "DENY" },
        { key: "Referrer-Policy", value: "no-referrer" },
        { key: "Permissions-Policy", value: "microphone=(self), camera=(), geolocation=(), payment=(), display-capture=()" },
      ],
    }];
  },
  async rewrites() {
    return [{ source: "/api/:path*", destination: `${api}/:path*` }];
  },
  transpilePackages: ["@kiro/contracts"],
};

export default nextConfig;
