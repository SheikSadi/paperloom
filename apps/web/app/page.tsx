import { HomeDesk } from "@/components/HomeDesk";

export const dynamic = "force-dynamic";

export default async function HomePage({
  searchParams,
}: {
  searchParams: Promise<{ auth?: string; reason?: string }>;
}) {
  const params = await searchParams;
  const authReason = params.auth === "error" ? params.reason || "unknown" : null;
  return <HomeDesk authReason={authReason} />;
}
