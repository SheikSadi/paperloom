import { forwardPolarWebhook } from "@/lib/polar-webhook";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

export async function POST(request: Request): Promise<Response> {
  const storage = (process.env.STORAGE || "local").trim().toLowerCase();
  return forwardPolarWebhook({
    request,
    apiUrl: process.env.API_URL || "http://localhost:8000",
    storage,
  });
}
