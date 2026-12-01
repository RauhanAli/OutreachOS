import { NextResponse, type NextRequest } from "next/server";

/**
 * Optimistic routing only. The `oos_session` cookie is a non-secret marker set alongside the httpOnly auth
 * cookies; real authorisation is enforced by the API on every request.
 */
export function proxy(request: NextRequest) {
  const signedIn = request.cookies.has("oos_session") || request.cookies.has("oos_access");
  const { pathname, search } = request.nextUrl;

  if (pathname.startsWith("/app") && !signedIn) {
    const url = new URL("/login", request.url);
    url.searchParams.set("next", pathname + search);
    return NextResponse.redirect(url);
  }
  if ((pathname === "/login" || pathname === "/register") && signedIn) {
    const next = request.nextUrl.searchParams.get("next");
    const safe = next && (next.startsWith("/app") || next.startsWith("/accept-invite")) && !next.startsWith("//") ? next : "/app";
    return NextResponse.redirect(new URL(safe, request.url));
  }
  return NextResponse.next();
}

export const config = {
  matcher: ["/app/:path*", "/login", "/register"],
};
