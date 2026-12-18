import { Reader } from "@/components/Reader";
import { gateHostedPage } from "@/lib/session";

export const dynamic = "force-dynamic";

export default async function PaperPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  await gateHostedPage(`/paper/${id}`);
  return <Reader paperId={id} />;
}
