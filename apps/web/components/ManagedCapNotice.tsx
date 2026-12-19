import Link from "next/link";
import { BYOK_SETTINGS_HREF, LOCAL_SETUP_URL, MANAGED_CAP_MESSAGE } from "@/lib/managed-cap";

export function ManagedCapNotice({
  message,
  compact = false,
  unavailable = false,
}: {
  message?: string | null;
  compact?: boolean;
  unavailable?: boolean;
}) {
  return (
    <div
      className={
        compact
          ? "rounded-xl border border-clay/30 bg-[#f8ece7] px-3 py-3 text-sm leading-6 text-ink"
          : "rounded-2xl border border-clay/30 bg-[#f8ece7] px-4 py-4 text-sm leading-6 text-ink"
      }
      role="status"
    >
      <p className="font-medium text-clay">
        {unavailable ? "Managed AI spend unavailable" : "Managed AI credit limit reached"}
      </p>
      <p className="mt-1">{message?.trim() || MANAGED_CAP_MESSAGE}</p>
      <div className="mt-3 flex flex-wrap gap-2">
        <Link href={BYOK_SETTINGS_HREF} className="rounded-full bg-pine px-3 py-1.5 text-sm text-sheet">
          Use your own API key
        </Link>
        <a
          href={LOCAL_SETUP_URL}
          className="rounded-full border border-line bg-sheet px-3 py-1.5 text-sm"
          target="_blank"
          rel="noreferrer"
        >
          Run PaperLoom locally
        </a>
      </div>
    </div>
  );
}
