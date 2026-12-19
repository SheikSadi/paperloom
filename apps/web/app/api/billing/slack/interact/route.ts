import { forwardBillingPublic } from "@/lib/billing-proxy";
import { apiBaseUrl } from "@/lib/session";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

export async function POST(request: Request): Promise<Response> {
  const storage = (process.env.STORAGE || "local").trim().toLowerCase();
  return forwardBillingPublic({
    request,
    apiUrl: apiBaseUrl(),
    storage,
    path: "/api/billing/slack/interact",
    forwardHeaders: ["x-slack-signature", "x-slack-request-timestamp", "content-type"],
  });
}
