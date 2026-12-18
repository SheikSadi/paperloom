import { NextRequest, NextResponse } from "next/server";
import {
  OAUTH_COOKIE,
  cookieFlags,
  googleAuthUrl,
  isConfiguredSecret,
  isGcp,
  newPkce,
  safeNext,
  signOAuthState,
} from "@/lib/session";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

export async function GET(request: NextRequest): Promise<Response> {
  if (!isGcp()) {
    return NextResponse.json({ detail: "Google sign-in is only used on the hosted desk." }, { status: 404 });
  }
  if (
    !isConfiguredSecret(process.env.GOOGLE_CLIENT_ID) ||
    !isConfiguredSecret(process.env.GOOGLE_CLIENT_SECRET) ||
    !isConfiguredSecret(process.env.INTERNAL_AUTH_SECRET)
  ) {
    return NextResponse.json({ detail: "Google sign-in is not configured." }, { status: 503 });
  }
  const next = safeNext(request.nextUrl.searchParams.get("next"));
  const pkce = newPkce();
  const response = NextResponse.redirect(googleAuthUrl(pkce.challenge, pkce.state));
  response.cookies.set(
    OAUTH_COOKIE,
    signOAuthState({ state: pkce.state, verifier: pkce.verifier, next }),
    cookieFlags(600),
  );
  return response;
}
