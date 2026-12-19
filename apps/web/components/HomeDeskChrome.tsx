import type { ReactNode } from "react";
import { AuthErrorBanner } from "@/components/AuthErrorBanner";

export function HomeDeskChrome({
  hosted,
  signedOut,
  authNotice,
  onDismissAuthNotice,
  children,
}: {
  hosted: boolean;
  signedOut: boolean;
  authNotice: string | null;
  onDismissAuthNotice: () => void;
  children?: ReactNode;
}) {
  return (
    <main className="mx-auto flex w-full max-w-3xl flex-col px-5 pb-24 pt-10 sm:px-8 sm:pt-16">
      <p className="text-xs font-semibold uppercase tracking-[0.22em] text-pine">
        {hosted ? "Hosted desk" : "Local desk"}
      </p>
      <h1 className="mt-3 max-w-xl font-display text-5xl leading-[1.05] tracking-tight text-ink sm:text-6xl">
        Read the paper.
        <span className="block text-pine">Keep the page.</span>
      </h1>
      <p className="mt-5 max-w-xl text-lg leading-relaxed text-muted">
        Paste an arXiv link, search the archive, or drop a PDF. The assistant works from the
        text and cites the page it used.
      </p>

      {signedOut && authNotice ? <AuthErrorBanner reason={authNotice} onDismiss={onDismissAuthNotice} /> : null}

      {signedOut ? (
        <div className="mt-8 flex justify-center sm:mt-10">
          <a
            href="/api/auth/google/start?next=/"
            className="inline-flex w-fit items-center justify-center rounded-full bg-ink px-5 py-2.5 text-center text-sm text-sheet hover:bg-pine"
          >
            Sign in with Google
          </a>
        </div>
      ) : null}

      {children}
    </main>
  );
}
