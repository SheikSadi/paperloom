import { NextResponse } from "next/server";
import { OAUTH_COOKIE, SESSION_COOKIE, authOrigin, cookieFlags } from "@/lib/session";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

export async function POST(): Promise<Response> {
  const response = NextResponse.redirect(`${authOrigin()}/`, 303);
  response.cookies.set(SESSION_COOKIE, "", cookieFlags(0));
  response.cookies.set(OAUTH_COOKIE, "", cookieFlags(0));
  return response;
}
