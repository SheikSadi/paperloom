"use client";

import { usePathname } from "next/navigation";
import { useSession } from "@/components/SessionProvider";

export function AccountMenu() {
  const pathname = usePathname();
  const session = useSession();

  if (session.storage !== "gcp") return null;
  if (!session.user) {
    const next = pathname && pathname.startsWith("/") ? pathname : "/";
    return (
      <a href={`/api/auth/google/start?next=${encodeURIComponent(next)}`} className="rounded-full bg-ink px-3 py-1 text-sheet hover:bg-pine">
        Sign in
      </a>
    );
  }
  const label = session.user.name || session.user.email || "Signed in";
  return (
    <form action="/api/auth/signout" method="post" className="flex items-center gap-3">
      <span className="hidden max-w-40 truncate sm:inline">{label}</span>
      <button type="submit" className="hover:text-ink">
        Sign out
      </button>
    </form>
  );
}
