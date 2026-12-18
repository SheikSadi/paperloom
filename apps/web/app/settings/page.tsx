import { SettingsForm } from "@/components/SettingsForm";
import { gateHostedPage } from "@/lib/session";

export const dynamic = "force-dynamic";

export default async function SettingsPage() {
  await gateHostedPage("/settings");
  return <SettingsForm />;
}
