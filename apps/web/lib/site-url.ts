export function publicSiteUrl(): string {
  const configured = (process.env.PAPERLOOM_PUBLIC_URL || "").trim().replace(/\/$/, "");
  if (configured.startsWith("https://")) return configured;
  return "https://research.ai4pbd.com";
}
