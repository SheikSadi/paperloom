import { NextResponse } from "next/server";
import { isGcp, readSession } from "@/lib/session";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

export async function GET(): Promise<Response> {
  const user = await readSession();
  return NextResponse.json({ storage: isGcp() ? "gcp" : "local", user });
}
