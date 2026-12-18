import { NextRequest, NextResponse } from "next/server";
import { isGcp, readSession } from "@/lib/session";
import { UpstreamAuthError, buildUpstreamHeaders, isHopHeader } from "@/lib/upstream";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

function origin(): string {
  return (process.env.API_URL || "http://localhost:8000").replace(/\/$/, "");
}

async function proxy(
  request: NextRequest,
  context: { params: Promise<{ path: string[] }> },
): Promise<Response> {
  const { path } = await context.params;
  const target = `${origin()}/api/${path.map(encodeURIComponent).join("/")}${request.nextUrl.search}`;
  const storage = isGcp() ? "gcp" : "local";
  let headers: Headers;
  try {
    headers = await buildUpstreamHeaders({
      storage,
      incoming: request.headers,
      audience: origin(),
      session: storage === "gcp" ? await readSession() : null,
      secret: process.env.INTERNAL_AUTH_SECRET || "",
    });
  } catch (error) {
    if (error instanceof UpstreamAuthError) {
      return NextResponse.json({ detail: error.message }, { status: error.status });
    }
    return NextResponse.json({ detail: "Could not authorize the API call." }, { status: 502 });
  }
  const init: RequestInit & { duplex?: "half" } = {
    method: request.method,
    headers,
    redirect: "manual",
  };
  if (request.method !== "GET" && request.method !== "HEAD") {
    init.body = request.body;
    init.duplex = "half";
  }
  const upstream = await fetch(target, init);
  const outgoing = new Headers();
  upstream.headers.forEach((value, key) => {
    if (!isHopHeader(key)) outgoing.set(key, value);
  });
  return new Response(upstream.body, { status: upstream.status, headers: outgoing });
}

export const GET = proxy;
export const POST = proxy;
export const PUT = proxy;
export const PATCH = proxy;
export const DELETE = proxy;
