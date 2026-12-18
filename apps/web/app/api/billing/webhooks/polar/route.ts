import { forwardPolarWebhook } from "@/lib/polar-webhook";
import { apiBaseUrl } from "@/lib/session";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

export async function POST(request: Request): Promise<Response> {
  const storage = (process.env.STORAGE || "local").trim().toLowerCase();
  return forwardPolarWebhook({
    request,
    apiUrl: apiBaseUrl(),
    storage,
  });
}
