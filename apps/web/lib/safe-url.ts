const ALLOWED = /^(https?:|mailto:)/i;

export function safeHref(href: string | undefined): string | null {
  if (!href) return null;
  const trimmed = href.trim();
  if (!trimmed || trimmed.startsWith("//")) return null;
  if (trimmed.startsWith("#") || trimmed.startsWith("/")) return trimmed;
  return ALLOWED.test(trimmed) ? trimmed : null;
}
