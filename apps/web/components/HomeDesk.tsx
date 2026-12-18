"use client";

import { useEffect, useRef, useState, type FormEvent } from "react";
import { useRouter } from "next/navigation";
import { TopBar } from "@/components/TopBar";
import { api } from "@/lib/api";
import type { ArxivHit, Paper, SessionView } from "@/lib/types";

const LOOKS_LIKE_ID =
  /^(?:arxiv:)?(?:\d{4}\.\d{4,5}(?:v\d+)?|[a-z-]+(?:\.[A-Za-z-]+)?\/\d{7}(?:v\d+)?)$/i;

function looksLikePaper(value: string): boolean {
  const text = value.trim();
  if (!text) return false;
  if (/arxiv\.org|alphaxiv\.org/i.test(text)) return true;
  return LOOKS_LIKE_ID.test(text.replace(/^https?:\/\//i, ""));
}

function yearOf(value: string | null): string {
  if (!value) return "";
  const match = value.match(/\d{4}/);
  return match ? match[0] : "";
}

export function HomeDesk() {
  const router = useRouter();
  const [query, setQuery] = useState("");
  const [papers, setPapers] = useState<Paper[]>([]);
  const [hits, setHits] = useState<ArxivHit[] | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [dragging, setDragging] = useState(false);
  const [hosted, setHosted] = useState(false);
  const [signedOut, setSignedOut] = useState(false);
  const dragDepth = useRef(0);

  useEffect(() => {
    let cancelled = false;
    fetch("/api/auth/session")
      .then((response) => response.json())
      .then(async (session: SessionView) => {
        if (cancelled) return;
        const gcp = session.storage === "gcp";
        setHosted(gcp);
        if (gcp && !session.user) {
          setSignedOut(true);
          return;
        }
        const body = await api<{ papers: Paper[] }>("/api/papers");
        if (!cancelled) setPapers(body.papers);
      })
      .catch(() => {
        if (!cancelled) setPapers([]);
      });
    return () => {
      cancelled = true;
    };
  }, []);

  async function openIdentifier(identifier: string) {
    const text = identifier.trim();
    if (!text) return;
    setBusy("Fetching the PDF from arXiv…");
    setError(null);
    try {
      const paper = await api<Paper>("/api/papers", {
        method: "POST",
        body: JSON.stringify({ identifier: text }),
      });
      router.push(`/paper/${paper.id}`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not open that paper.");
      setBusy(null);
    }
  }

  async function search() {
    const text = query.trim();
    if (!text) return;
    setBusy("Searching arXiv…");
    setError(null);
    try {
      const body = await api<{ results: ArxivHit[] }>(
        `/api/arxiv/search?q=${encodeURIComponent(text)}`,
      );
      setHits(body.results);
      setBusy(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Search failed.");
      setBusy(null);
    }
  }

  async function upload(file: File) {
    setBusy(`Reading ${file.name}…`);
    setError(null);
    const form = new FormData();
    form.set("file", file);
    try {
      const paper = await api<Paper>("/api/papers/upload", { method: "POST", body: form });
      router.push(`/paper/${paper.id}`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not read that PDF.");
      setBusy(null);
    }
  }

  function onSubmit(event: FormEvent) {
    event.preventDefault();
    if (looksLikePaper(query)) void openIdentifier(query);
    else void search();
  }

  return (
    <div
      className="min-h-dvh"
      onDragEnter={(event) => {
        event.preventDefault();
        dragDepth.current += 1;
        setDragging(true);
      }}
      onDragOver={(event) => event.preventDefault()}
      onDragLeave={() => {
        dragDepth.current -= 1;
        if (dragDepth.current <= 0) {
          dragDepth.current = 0;
          setDragging(false);
        }
      }}
      onDrop={(event) => {
        event.preventDefault();
        dragDepth.current = 0;
        setDragging(false);
        const file = event.dataTransfer.files?.[0];
        if (file && !signedOut) void upload(file);
      }}
    >
      <TopBar />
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

        {signedOut ? (
          <a
            href="/api/auth/google/start?next=/"
            className="mt-10 inline-flex rounded-full bg-ink px-5 py-2.5 text-sm text-sheet hover:bg-pine"
          >
            Sign in with Google
          </a>
        ) : null}

        <form
          hidden={signedOut}
          onSubmit={onSubmit}
          className={`mt-10 rounded-2xl border bg-sheet p-3 shadow-sheet transition ${
            dragging ? "border-pine" : "border-line"
          }`}
        >
          <label className="sr-only" htmlFor="paper-query">
            arXiv URL, id, or search
          </label>
          <input
            id="paper-query"
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            placeholder="2301.07041, an arXiv URL, or a few words"
            className="w-full bg-transparent px-3 py-3 text-lg outline-none placeholder:text-muted/70"
            autoFocus
          />
          <div className="mt-1 flex flex-wrap items-center justify-between gap-3 px-1 pb-1">
            <label className="cursor-pointer rounded-full px-3 py-2 text-sm text-muted hover:bg-room hover:text-ink">
              Drop a PDF, or browse
              <input
                type="file"
                accept="application/pdf,.pdf"
                className="sr-only"
                onChange={(event) => {
                  const file = event.target.files?.[0];
                  if (file) void upload(file);
                }}
              />
            </label>
            <div className="flex gap-2">
              <button
                type="button"
                onClick={() => void search()}
                className="rounded-full px-4 py-2 text-sm text-ink hover:bg-room"
              >
                Search
              </button>
              <button
                type="submit"
                className="rounded-full bg-pine px-4 py-2 text-sm font-medium text-sheet"
              >
                Open
              </button>
            </div>
          </div>
        </form>

        {signedOut ? null : busy ? <p className="mt-4 text-sm text-pine">{busy}</p> : null}
        {error ? (
          <p className="mt-4 rounded-xl border border-clay/30 bg-[#f8ece7] px-4 py-3 text-sm text-clay">
            {error}
          </p>
        ) : null}

        {!signedOut && hits ? (
          <section className="mt-10">
            <h2 className="text-xs font-semibold uppercase tracking-[0.18em] text-muted">
              arXiv
            </h2>
            {hits.length === 0 ? (
              <p className="mt-3 text-sm text-muted">No matches.</p>
            ) : (
              <ul className="mt-3 divide-y divide-line border-y border-line">
                {hits.map((hit) => (
                  <li key={hit.arxiv_id}>
                    <button
                      type="button"
                      onClick={() => void openIdentifier(hit.arxiv_id)}
                      className="block w-full py-4 text-left hover:bg-sheet/70"
                    >
                      <span className="font-display text-xl leading-snug">{hit.title}</span>
                      <span className="mt-1 block text-sm text-muted">
                        {hit.authors.slice(0, 4).join(", ")}
                        {hit.authors.length > 4 ? " et al." : ""} · {hit.arxiv_id}
                        {yearOf(hit.published) ? ` · ${yearOf(hit.published)}` : ""}
                      </span>
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </section>
        ) : null}

        {signedOut ? null : (
        <section className="mt-14">
          <h2 className="text-xs font-semibold uppercase tracking-[0.18em] text-muted">
            Recently opened
          </h2>
          {papers.length === 0 ? (
            <p className="mt-4 text-sm text-muted">Nothing on the desk yet.</p>
          ) : (
            <ul className="mt-3 divide-y divide-line border-y border-line">
              {papers.map((paper) => (
                <li key={paper.id}>
                  <a href={`/paper/${paper.id}`} className="block py-4 hover:bg-sheet/70">
                    <span className="font-display text-xl leading-snug">{paper.title}</span>
                    <span className="mt-1 block text-sm text-muted">
                      {paper.authors.slice(0, 3).join(", ") || paper.filename || "Uploaded PDF"}
                      {paper.arxiv_id ? ` · ${paper.arxiv_id}` : ""}
                      {paper.page_count ? ` · ${paper.page_count} pages` : ""}
                    </span>
                  </a>
                </li>
              ))}
            </ul>
          )}
        </section>
        )}
      </main>
    </div>
  );
}
