"use client";

import { useEffect, useState } from "react";
import { usePathname } from "next/navigation";
import type { SessionView } from "@/lib/types";

export function AccountMenu() {
  const pathname = usePathname();
  const [session, setSession] = useState<SessionView | null>(null);

  useEffect(() => {
    let cancelled = false;
    fetch("/api/auth/session")
      .then((response) => response.json())
      .then((body: SessionView) => {
        if (!cancelled) setSession(body);
      })
      .catch(() => {
        if (!cancelled) setSession(null);
      });
    return () => {
      cancelled = true;
    };
  }, []);

  if (!session || session.storage !== "gcp") return null;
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
