import { authErrorMessage } from "@/lib/auth-ui";

export function AuthErrorBanner({
  reason,
  onDismiss,
}: {
  reason: string;
  onDismiss: () => void;
}) {
  return (
    <div
      role="alert"
      className="mt-8 w-full rounded-2xl border border-clay/30 bg-[#f8ece7] px-4 py-3 text-sm text-clay sm:mt-10"
    >
      <p>{authErrorMessage(reason)}</p>
      <div className="mt-3 flex flex-wrap items-center gap-2">
        <a
          href="/api/auth/google/start?next=/"
          className="inline-flex w-fit items-center justify-center rounded-full bg-ink px-4 py-2 text-sm text-sheet hover:bg-pine"
        >
          Try again
        </a>
        <button
          type="button"
          onClick={onDismiss}
          className="rounded-full px-3 py-2 text-sm text-clay hover:bg-sheet/70"
        >
          Dismiss
        </button>
      </div>
    </div>
  );
}
