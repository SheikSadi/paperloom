import type { ReactNode } from "react";
import Link from "next/link";
import { AccountMenu } from "@/components/AccountMenu";
import { FeedbackMenu } from "@/components/FeedbackMenu";
import { Mark } from "@/components/Mark";

export function TopBar({ trailing }: { trailing?: ReactNode }) {
  return (
    <header className="relative z-40 flex min-h-14 shrink-0 flex-nowrap items-center justify-between gap-x-2 overflow-x-hidden px-3 py-1 sm:gap-3 sm:px-6">
      <Link
        href="/"
        className="flex min-h-11 shrink-0 items-center gap-2.5 rounded-sm text-ink focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-pine"
      >
        <Mark className="h-7 w-7 shrink-0" />
        <span
          className={`font-display text-lg tracking-tight ${trailing ? "hidden sm:inline" : "hidden min-[360px]:inline"}`}
        >
          PaperLoom
        </span>
      </Link>
      <nav className="ml-auto flex min-w-0 flex-nowrap items-center justify-end gap-0.5 text-xs text-muted sm:gap-2 sm:text-sm">
        {trailing}
        <a
          href="/changelog"
          className="inline-flex min-h-11 items-center justify-center rounded-sm px-1 hover:text-ink focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-pine sm:px-1.5"
        >
          Changelog
        </a>
        <FeedbackMenu />
        <a
          href="/settings"
          className="inline-flex min-h-11 items-center justify-center rounded-sm px-1 hover:text-ink focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-pine sm:px-1.5"
        >
          Settings
        </a>
        <AccountMenu />
      </nav>
    </header>
  );
}
