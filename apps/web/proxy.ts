import { NextResponse } from "next/server";
import type { NextRequest } from "next/server";

/**
 * Optional site-wide password for cloud demos (HTTP Basic auth). Enabled only when SITE_PASSWORD is set, so local
 * development is unchanged. Covers pages and the /api proxy; the event WebSocket and LiveKit media need a signed-in
 * session token anyway. Any username works; only the password is checked.
 */
export function proxy(request: NextRequest) {
  const password = process.env.SITE_PASSWORD;
  if (!password) return NextResponse.next();
  const header = request.headers.get("authorization") ?? "";
  if (header.startsWith("Basic ")) {
    try {
      const decoded = atob(header.slice(6));
      const given = decoded.slice(decoded.indexOf(":") + 1);
      if (given.length === password.length && timingSafeEqual(given, password)) return NextResponse.next();
    } catch {
      /* fall through */
    }
  }
  return new NextResponse("Kiro demo: password required.", {
    status: 401,
    headers: { "WWW-Authenticate": 'Basic realm="Kiro demo", charset="UTF-8"' },
  });
}

function timingSafeEqual(a: string, b: string) {
  let diff = 0;
  for (let i = 0; i < a.length; i++) diff |= a.charCodeAt(i) ^ b.charCodeAt(i);
  return diff === 0;
}

export const config = {
  matcher: ["/((?!_next/static|_next/image|favicon.ico).*)"],
};
