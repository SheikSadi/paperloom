import type { ReactNode } from "react";
import Link from "next/link";
import { AccountMenu } from "@/components/AccountMenu";
import { Mark } from "@/components/Mark";

export function TopBar({ trailing }: { trailing?: ReactNode }) {
  return (
    <header className="flex h-14 shrink-0 items-center justify-between px-4 sm:px-6">
      <Link href="/" className="flex items-center gap-2.5 text-ink">
        <Mark className="h-7 w-7" />
        <span className="font-display text-lg tracking-tight">PaperLoom</span>
      </Link>
      <nav className="flex items-center gap-4 text-sm text-muted">
        {trailing}
        <a href="/settings" className="hover:text-ink">
          Settings
        </a>
        <AccountMenu />
      </nav>
    </header>
  );
}
