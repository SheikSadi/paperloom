import { forwardBillingPublic } from "@/lib/billing-proxy";
import { apiBaseUrl } from "@/lib/session";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

async function proxy(request: Request): Promise<Response> {
  const storage = (process.env.STORAGE || "local").trim().toLowerCase();
  return forwardBillingPublic({
    request,
    apiUrl: apiBaseUrl(),
    storage,
    path: "/api/billing/topup/confirm",
    forwardHeaders: ["content-type"],
  });
}

export const GET = proxy;
export const POST = proxy;
