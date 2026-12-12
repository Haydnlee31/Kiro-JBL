import { NextResponse } from "next/server";
import type { NextRequest } from "next/server";

function authorized(request: NextRequest, password: string) {
  const header = request.headers.get("authorization") ?? "";
  if (header.startsWith("Basic ")) {
    try {
      const decoded = atob(header.slice(6));
      const given = decoded.slice(decoded.indexOf(":") + 1);
      return given.length === password.length && timingSafeEqual(given, password);
    } catch {
      /* fall through */
    }
  }
  return false;
}

function timingSafeEqual(a: string, b: string) {
  let diff = 0;
  for (let i = 0; i < a.length; i++) diff |= a.charCodeAt(i) ^ b.charCodeAt(i);
  return diff === 0;
}

function connectSources() {
  const sources = new Set(["'self'"]);
  const api = process.env.WS_PUBLIC_URL || process.env.KIRO_API_ORIGIN?.replace(/^http/, "ws");
  for (const value of [api, process.env.LIVEKIT_URL]) {
    if (!value || !URL.canParse(value)) continue;
    const url = new URL(value);
    if (!/^wss?:$/.test(url.protocol) || url.hostname.includes("*")) continue;
    sources.add(url.origin);
    if (value === process.env.LIVEKIT_URL) {
      sources.add(url.origin.replace(/^ws/, "http"));
      if (url.hostname.endsWith(".livekit.cloud")) {
        sources.add("wss://*.livekit.cloud");
        sources.add("https://*.livekit.cloud");
      }
    }
  }
  if (process.env.NODE_ENV === "development") {
    for (const host of ["localhost", "127.0.0.1"]) {
      sources.add(`ws://${host}:*`);
      sources.add(`http://${host}:*`);
    }
  }
  return Array.from(sources).join(" ");
}

export function proxy(request: NextRequest) {
  const password = process.env.SITE_PASSWORD;
  if (password && !authorized(request, password)) {
    return new NextResponse("Kiro: password required.", {
      status: 401,
      headers: { "WWW-Authenticate": 'Basic realm="Kiro", charset="UTF-8"', "Cache-Control": "no-store" },
    });
  }
  const production = process.env.NODE_ENV === "production";
  const path = request.nextUrl.pathname;
  if (production && (path === "/design" || path.startsWith("/design/"))) {
    return new NextResponse(null, { status: 404 });
  }
  const headers = new Headers(request.headers);
  headers.delete("authorization");
  if (path.startsWith("/api/")) return NextResponse.next({ request: { headers } });
  const nonce = Buffer.from(crypto.randomUUID()).toString("base64");
  const policy = [
    "default-src 'self'",
    `script-src 'self' 'nonce-${nonce}' 'strict-dynamic'${production ? "" : " 'unsafe-eval'"}`,
    "style-src 'self' 'unsafe-inline'",
    `connect-src ${connectSources()}`,
    "img-src 'self' data: blob:",
    "font-src 'self'",
    "media-src 'self' blob:",
    "worker-src 'self' blob:",
    "frame-ancestors 'none'",
    "form-action 'self'",
    "base-uri 'none'",
    "object-src 'none'",
  ].join("; ");
  headers.set("Content-Security-Policy", policy);
  headers.set("x-nonce", nonce);
  const response = NextResponse.next({ request: { headers } });
  response.headers.set("Content-Security-Policy", policy);
  response.headers.set("Cache-Control", "private, no-store");
  return response;
}

export const config = {
  matcher: ["/((?!_next/static|_next/image|favicon.ico).*)"],
};
