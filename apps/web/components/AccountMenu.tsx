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
      <a
        href={`/api/auth/google/start?next=${encodeURIComponent(next)}`}
        className="inline-flex min-h-11 items-center rounded-full bg-ink px-3 text-sheet hover:bg-pine focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-pine"
      >
        Sign in
      </a>
    );
  }
  const label = session.user.name || session.user.email || "Signed in";
  return (
    <form action="/api/auth/signout" method="post" className="flex items-center gap-3">
      <span className="hidden max-w-40 truncate sm:inline">{label}</span>
      <button
        type="submit"
        className="inline-flex min-h-11 items-center rounded-sm px-1.5 hover:text-ink focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-pine"
      >
        Sign out
      </button>
    </form>
  );
}
