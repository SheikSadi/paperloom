"use client";

import {
  forwardRef,
  useEffect,
  useImperativeHandle,
  useRef,
  useState,
} from "react";
import { getDocument, GlobalWorkerOptions, TextLayer, type PDFDocumentProxy } from "pdfjs-dist";

GlobalWorkerOptions.workerSrc = "/pdf.worker.min.mjs";

export type PdfHandle = {
  jumpToPage: (page: number) => void;
};

type QuotePop = { text: string; x: number; y: number };

export const PdfViewer = forwardRef<
  PdfHandle,
  { paperId: string; onQuote: (text: string, page: number) => void }
>(function PdfViewer({ paperId, onQuote }, ref) {
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const textRef = useRef<HTMLDivElement>(null);
  const scrollRef = useRef<HTMLDivElement>(null);
  const pdfRef = useRef<PDFDocumentProxy | null>(null);
  const [page, setPage] = useState(1);
  const [pageCount, setPageCount] = useState(0);
  const [scale, setScale] = useState(1.15);
  const [error, setError] = useState<string | null>(null);
  const [ready, setReady] = useState(false);
  const [quote, setQuote] = useState<QuotePop | null>(null);
  const [draftPage, setDraftPage] = useState("1");
  const keepQuote = useRef(false);

  useImperativeHandle(ref, () => ({
    jumpToPage(next: number) {
      setPage((current) => {
        const total = pdfRef.current?.numPages ?? current;
        return Math.min(Math.max(1, next), total);
      });
      scrollRef.current?.scrollTo({ top: 0, behavior: "smooth" });
    },
  }));

  useEffect(() => {
    let cancelled = false;
    setReady(false);
    setError(null);
    const loading = getDocument({ url: `/api/papers/${paperId}/pdf` });
    loading.promise
      .then((pdf) => {
        if (cancelled) {
          void pdf.destroy();
          return;
        }
        pdfRef.current = pdf;
        setPageCount(pdf.numPages);
        setPage(1);
        setReady(true);
      })
      .catch(() => {
        if (!cancelled) setError("The PDF could not be opened.");
      });
    return () => {
      cancelled = true;
      loading.destroy();
      void pdfRef.current?.destroy();
      pdfRef.current = null;
    };
  }, [paperId]);

  useEffect(() => {
    setDraftPage(String(page));
    setQuote(null);
  }, [page, scale]);

  useEffect(() => {
    function onSelectionChange() {
      if (keepQuote.current) return;
      const selection = window.getSelection();
      const layer = textRef.current;
      if (
        !selection ||
        selection.isCollapsed ||
        !layer ||
        !selection.anchorNode ||
        !layer.contains(selection.anchorNode)
      ) {
        setQuote(null);
      }
    }
    document.addEventListener("selectionchange", onSelectionChange);
    return () => document.removeEventListener("selectionchange", onSelectionChange);
  }, []);

  useEffect(() => {
    const pdf = pdfRef.current;
    const canvas = canvasRef.current;
    const textLayer = textRef.current;
    if (!pdf || !canvas || !textLayer || !ready) return;
    let cancelled = false;
    const context = canvas.getContext("2d");
    if (!context) return;
    let renderTask: { cancel: () => void; promise: Promise<void> } | null = null;
    let layer: TextLayer | null = null;

    void (async () => {
      const pdfPage = await pdf.getPage(page);
      if (cancelled) return;
      const viewport = pdfPage.getViewport({ scale });
      const outputScale = window.devicePixelRatio || 1;
      canvas.width = Math.floor(viewport.width * outputScale);
      canvas.height = Math.floor(viewport.height * outputScale);
      canvas.style.width = `${viewport.width}px`;
      canvas.style.height = `${viewport.height}px`;
      textLayer.style.width = `${viewport.width}px`;
      textLayer.style.height = `${viewport.height}px`;
      textLayer.replaceChildren();
      const transform = outputScale !== 1 ? [outputScale, 0, 0, outputScale, 0, 0] : undefined;
      renderTask = pdfPage.render({ canvasContext: context, viewport, transform });
      await renderTask.promise;
      if (cancelled) return;
      layer = new TextLayer({
        textContentSource: pdfPage.streamTextContent(),
        container: textLayer,
        viewport,
      });
      await layer.render();
    })().catch(() => {
      if (!cancelled) setError("This page could not be drawn.");
    });

    return () => {
      cancelled = true;
      renderTask?.cancel();
      layer?.cancel();
    };
  }, [page, scale, ready]);

  function onMouseUp() {
    const selection = window.getSelection();
    const host = scrollRef.current;
    const layer = textRef.current;
    if (!selection || selection.isCollapsed || !host || !layer || !selection.anchorNode) {
      setQuote(null);
      return;
    }
    if (!layer.contains(selection.anchorNode)) {
      setQuote(null);
      return;
    }
    const text = selection.toString().replace(/\s+/g, " ").trim();
    if (text.length < 2) {
      setQuote(null);
      return;
    }
    const rect = selection.getRangeAt(0).getBoundingClientRect();
    const bounds = host.getBoundingClientRect();
    setQuote({
      text,
      x: rect.left - bounds.left + host.scrollLeft,
      y: Math.max(8, rect.top - bounds.top + host.scrollTop - 42),
    });
  }

  function commitPage() {
    const next = Number(draftPage);
    if (!Number.isFinite(next)) return;
    setPage(Math.min(Math.max(1, Math.round(next)), pageCount || 1));
  }

  return (
    <div className="flex h-full min-h-0 flex-col bg-[#efe8da]">
      <div className="flex h-12 shrink-0 items-center justify-between gap-3 border-b border-line px-3">
        <div className="flex items-center gap-1 text-sm">
          <button
            type="button"
            className="rounded-md px-2 py-1 hover:bg-sheet"
            onClick={() => setPage((current) => Math.max(1, current - 1))}
            aria-label="Previous page"
          >
            ←
          </button>
          <form
            onSubmit={(event) => {
              event.preventDefault();
              commitPage();
            }}
          >
            <input
              aria-label="Page number"
              value={draftPage}
              onChange={(event) => setDraftPage(event.target.value)}
              onBlur={commitPage}
              className="w-12 rounded-md border border-line bg-sheet px-2 py-1 text-center"
            />
          </form>
          <span className="text-muted">/ {pageCount || "–"}</span>
          <button
            type="button"
            className="rounded-md px-2 py-1 hover:bg-sheet"
            onClick={() => setPage((current) => Math.min(pageCount || current, current + 1))}
            aria-label="Next page"
          >
            →
          </button>
        </div>
        <div className="flex items-center gap-1 text-sm">
          <button
            type="button"
            className="rounded-md px-2 py-1 hover:bg-sheet"
            onClick={() => setScale((current) => Math.max(0.7, Number((current - 0.15).toFixed(2))))}
            aria-label="Zoom out"
          >
            −
          </button>
          <span className="w-12 text-center text-muted">{Math.round(scale * 100)}%</span>
          <button
            type="button"
            className="rounded-md px-2 py-1 hover:bg-sheet"
            onClick={() => setScale((current) => Math.min(2.5, Number((current + 0.15).toFixed(2))))}
            aria-label="Zoom in"
          >
            +
          </button>
        </div>
      </div>
      <div ref={scrollRef} onMouseUp={onMouseUp} className="relative min-h-0 flex-1 overflow-auto">
        {error ? <p className="p-6 text-sm text-clay">{error}</p> : null}
        <div className="mx-auto my-6 w-fit shadow-sheet">
          <div className="relative bg-white">
            <canvas ref={canvasRef} />
            <div ref={textRef} className="textLayer" />
          </div>
        </div>
        {quote ? (
          <button
            type="button"
            className="absolute z-10 rounded-full bg-ink px-3 py-1.5 text-xs font-medium text-sheet shadow-sheet"
            style={{ left: quote.x, top: quote.y }}
            onMouseDown={(event) => {
              keepQuote.current = true;
              event.preventDefault();
            }}
            onClick={() => {
              keepQuote.current = false;
              onQuote(quote.text, page);
              setQuote(null);
              window.getSelection()?.removeAllRanges();
            }}
          >
            Ask PaperLoom
          </button>
        ) : null}
      </div>
    </div>
  );
});
