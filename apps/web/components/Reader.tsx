"use client";

import dynamic from "next/dynamic";
import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { AccountMenu } from "@/components/AccountMenu";
import { Assistant } from "@/components/Assistant";
import { Mark } from "@/components/Mark";
import type { PdfHandle } from "@/components/PdfViewer";
import { api } from "@/lib/api";
import { dedupeThreadMessages } from "@/lib/chat-messages";
import type { ChatMessage, Paper, Quote } from "@/lib/types";

const PdfViewer = dynamic(() => import("@/components/PdfViewer").then((mod) => mod.PdfViewer), {
  ssr: false,
  loading: () => (
    <div className="grid h-full place-items-center text-sm text-muted">Opening the PDF…</div>
  ),
});

export function Reader({ paperId }: { paperId: string }) {
  const pdfRef = useRef<PdfHandle>(null);
  const hostRef = useRef<HTMLDivElement>(null);
  const dragging = useRef(false);
  const [paper, setPaper] = useState<Paper | null>(null);
  const [missing, setMissing] = useState(false);
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [threadId, setThreadId] = useState<string | null>(null);
  const [loaded, setLoaded] = useState(false);
  const [quote, setQuote] = useState<Quote | null>(null);
  const [pane, setPane] = useState<"pdf" | "chat">("pdf");
  const [ratio, setRatio] = useState(0.62);

  useEffect(() => {
    let cancelled = false;
    async function load() {
      try {
        const next = await api<Paper>(`/api/papers/${paperId}`);
        if (cancelled) return;
        setPaper(next);
      } catch {
        if (!cancelled) setMissing(true);
        return;
      }
      try {
        const threads = await api<{ threads: { id: string }[] }>(`/api/papers/${paperId}/threads`);
        const latest = threads.threads[0];
        if (!latest || cancelled) return;
        const thread = await api<{ messages: ChatMessage[] }>(`/api/threads/${latest.id}`);
        if (cancelled) return;
        setThreadId(latest.id);
        setMessages(dedupeThreadMessages(thread.messages));
      } catch {
        /* The PDF pane does not wait on the assistant thread. */
      } finally {
        if (!cancelled) setLoaded(true);
      }
    }
    void load();
    return () => {
      cancelled = true;
    };
  }, [paperId]);

  useEffect(() => {
    function move(event: PointerEvent) {
      if (!dragging.current || !hostRef.current) return;
      const bounds = hostRef.current.getBoundingClientRect();
      const next = (event.clientX - bounds.left) / bounds.width;
      setRatio(Math.min(0.78, Math.max(0.32, next)));
    }
    function stop() {
      dragging.current = false;
    }
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", stop);
    return () => {
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", stop);
    };
  }, []);

  if (missing) {
    return (
      <div className="grid min-h-dvh place-items-center px-6 text-center">
        <div>
          <p className="font-display text-3xl">This paper is not on the desk.</p>
          <Link href="/" className="mt-4 inline-block text-sm text-pine">
            Back home
          </Link>
        </div>
      </div>
    );
  }

  return (
    <div className="flex h-dvh flex-col">
      <header className="flex h-14 shrink-0 items-center gap-3 border-b border-line bg-sheet/80 px-3 backdrop-blur sm:px-4">
        <Link href="/" className="flex items-center gap-2 text-sm text-muted hover:text-ink">
          <Mark className="h-6 w-6" />
          <span className="hidden sm:inline">Desk</span>
        </Link>
        <h1 className="min-w-0 flex-1 truncate font-display text-lg">
          {paper?.title ?? (loaded ? "Untitled" : "Opening…")}
        </h1>
        <AccountMenu />
        <div className="flex rounded-full border border-line p-0.5 text-xs md:hidden">
          <button
            type="button"
            className={`rounded-full px-3 py-1 ${pane === "pdf" ? "bg-ink text-sheet" : ""}`}
            onClick={() => setPane("pdf")}
          >
            PDF
          </button>
          <button
            type="button"
            className={`rounded-full px-3 py-1 ${pane === "chat" ? "bg-ink text-sheet" : ""}`}
            onClick={() => setPane("chat")}
          >
            Ask
          </button>
        </div>
      </header>
      <div
        ref={hostRef}
        className="reader-split min-h-0 flex-1"
        data-pane={pane}
        style={{ ["--split" as string]: `${ratio * 100}%` }}
      >
        <div className="reader-pdf">
          <PdfViewer
            ref={pdfRef}
            paperId={paperId}
            onQuote={(text, page) => {
              setQuote({ text, page });
              setPane("chat");
            }}
          />
        </div>
        <div
          role="separator"
          aria-orientation="vertical"
          aria-label="Resize reader"
          tabIndex={0}
          className="reader-handle"
          onPointerDown={() => {
            dragging.current = true;
          }}
          onKeyDown={(event) => {
            if (event.key === "ArrowLeft") {
              event.preventDefault();
              setRatio((current) => Math.max(0.32, Number((current - 0.04).toFixed(2))));
            } else if (event.key === "ArrowRight") {
              event.preventDefault();
              setRatio((current) => Math.min(0.78, Number((current + 0.04).toFixed(2))));
            }
          }}
        />
        <div className="reader-chat">
          {loaded ? (
            <Assistant
              paperId={paperId}
              title={paper?.title ?? "This paper"}
              initialMessages={messages}
              initialThreadId={threadId}
              quote={quote}
              onQuoteUsed={() => setQuote(null)}
              onJump={(page) => {
                pdfRef.current?.jumpToPage(page);
                setPane("pdf");
              }}
            />
          ) : (
            <div className="grid h-full place-items-center text-sm text-muted">Opening the thread…</div>
          )}
        </div>
      </div>
    </div>
  );
}
