import { TopBar } from "@/components/TopBar";
import { loadChangelog } from "@/lib/changelog";

export const dynamic = "force-static";

export const metadata = {
  title: "Changelog · PaperLoom",
  description: "User-facing changes to PaperLoom, newest first.",
};

export default function ChangelogPage() {
  const entries = loadChangelog();
  return (
    <div className="min-h-dvh">
      <TopBar />
      <main className="mx-auto w-full max-w-3xl px-5 py-10 sm:px-8">
        <p className="text-xs font-semibold uppercase tracking-[0.18em] text-pine">Community</p>
        <h1 className="mt-2 font-display text-4xl tracking-tight sm:text-5xl">Changelog</h1>
        <p className="mt-4 max-w-2xl text-sm leading-6 text-muted">
          PaperLoom is open source. This page is rendered from{" "}
          <span className="font-medium text-ink">CHANGELOG.md</span> in the repository, so it does
          not call GitHub at runtime. Newest changes are first.
        </p>
        <p className="mt-3 text-sm">
          <a
            href="https://github.com/SheikSadi/paperloom/commits/main"
            className="text-pine underline underline-offset-2"
          >
            Full commit history
          </a>
          {" · "}
          <a
            href="https://github.com/SheikSadi/paperloom/pulls?q=is%3Apr"
            className="text-pine underline underline-offset-2"
          >
            Pull requests
          </a>
        </p>
        <ol className="mt-10 space-y-6">
          {entries.map((entry) => (
            <li key={`${entry.date}-${entry.title}`} className="rounded-2xl border border-line bg-sheet p-5 shadow-sheet">
              <p className="text-xs font-semibold uppercase tracking-[0.16em] text-muted">{entry.date}</p>
              <h2 className="mt-2 font-display text-2xl tracking-tight">{entry.title}</h2>
              <p className="mt-3 text-sm leading-6 text-ink">{entry.summary}</p>
              {entry.href ? (
                <a
                  href={entry.href}
                  className="mt-3 inline-block text-sm text-pine underline underline-offset-2"
                >
                  {entry.label ?? "Source change"}
                </a>
              ) : (
                <p className="mt-3 text-sm text-muted">This change is the current release note.</p>
              )}
            </li>
          ))}
        </ol>
      </main>
    </div>
  );
}
