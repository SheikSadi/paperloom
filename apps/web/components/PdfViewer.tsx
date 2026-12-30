"use client";

import {
  forwardRef,
  useEffect,
  useImperativeHandle,
  useRef,
  useState,
} from "react";
import { getDocument, GlobalWorkerOptions, TextLayer, type PDFDocumentProxy } from "pdfjs-dist";
import {
  createPdfLoadSession,
  pdfPageCountLabel,
  shouldShowPdfLoading,
} from "@/lib/pdf-load";

if (typeof window !== "undefined") {
  GlobalWorkerOptions.workerSrc = "/pdf.worker.min.mjs";
}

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
  const sessionRef = useRef(createPdfLoadSession());
  const [page, setPage] = useState(1);
  const [pageCount, setPageCount] = useState(0);
  const [scale, setScale] = useState(1.15);
  const [fitWidth, setFitWidth] = useState(false);
  const [pageWidth, setPageWidth] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const [ready, setReady] = useState(false);
  const [painted, setPainted] = useState(false);
  const [quote, setQuote] = useState<QuotePop | null>(null);
  const [draftPage, setDraftPage] = useState("1");
  const keepQuote = useRef(false);
  const fitWidthRef = useRef(false);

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
    const session = sessionRef.current;
    const loadId = session.begin();
    let cancelled = false;
    let pdf: PDFDocumentProxy | null = null;
    setReady(false);
    setPainted(false);
    setError(null);
    setPageCount(0);
    setPage(1);

    const loading = getDocument({
      url: `/api/papers/${paperId}/pdf`,
      withCredentials: true,
    });

    void loading.promise
      .then((doc) => {
        if (cancelled || !session.isCurrent(loadId)) {
          void doc.destroy();
          return;
        }
        pdf = doc;
        pdfRef.current = doc;
        setPageCount(doc.numPages);
        setPage(1);
        setReady(true);
      })
      .catch(() => {
        if (!cancelled && session.isCurrent(loadId)) {
          setError("The PDF could not be opened.");
        }
      });

    return () => {
      cancelled = true;
      session.cancelRender();
      pdfRef.current = null;
      // Destroying the loading task can tear down the shared pdf.js worker and
      // stall the next StrictMode mount. Ignore a stale result instead.
      if (pdf) void pdf.destroy();
    };
  }, [paperId]);

  useEffect(() => {
    setDraftPage(String(page));
    setQuote(null);
  }, [page, scale]);

  useEffect(() => {
    const host = scrollRef.current;
    if (!host) return;
    const narrow = window.matchMedia("(max-width: 767px)");
    function applyFit(force: boolean) {
      if (!pageWidth) return;
      if (!narrow.matches) {
        if (fitWidthRef.current) {
          fitWidthRef.current = false;
          setFitWidth(false);
          setScale(1.15);
        }
        return;
      }
      if (!force && !fitWidthRef.current) return;
      const hostWidth = scrollRef.current?.clientWidth ?? 0;
      const width = Math.max(160, hostWidth - 16);
      fitWidthRef.current = true;
      setFitWidth(true);
      setScale(Number(Math.max(0.4, Math.min(2.5, width / pageWidth)).toFixed(3)));
    }
    applyFit(true);
    const observer = new ResizeObserver(() => applyFit(false));
    observer.observe(host);
    const onNarrow = () => applyFit(true);
    narrow.addEventListener("change", onNarrow);
    return () => {
      observer.disconnect();
      narrow.removeEventListener("change", onNarrow);
    };
  }, [pageWidth, ready]);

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
    const textLayerEl = textRef.current;
    if (!pdf || !canvas || !textLayerEl || !ready) return;
    const session = sessionRef.current;
    const renderId = session.begin();
    let cancelled = false;
    const context = canvas.getContext("2d", { alpha: false });
    if (!context) return;

    void (async () => {
      const pdfPage = await pdf.getPage(page);
      if (cancelled || !session.isCurrent(renderId)) return;
      const base = pdfPage.getViewport({ scale: 1 });
      setPageWidth(base.width);
      const viewport = pdfPage.getViewport({ scale });
      const outputScale = window.devicePixelRatio || 1;
      canvas.width = Math.floor(viewport.width * outputScale);
      canvas.height = Math.floor(viewport.height * outputScale);
      canvas.style.width = `${viewport.width}px`;
      canvas.style.height = `${viewport.height}px`;
      textLayerEl.style.width = `${viewport.width}px`;
      textLayerEl.style.height = `${viewport.height}px`;
      textLayerEl.replaceChildren();
      const transform = outputScale !== 1 ? [outputScale, 0, 0, outputScale, 0, 0] : undefined;
      const renderTask = pdfPage.render({ canvasContext: context, viewport, transform });
      session.setRenderTask(renderTask);
      await renderTask.promise;
      if (cancelled || !session.isCurrent(renderId)) return;
      const layer = new TextLayer({
        textContentSource: pdfPage.streamTextContent(),
        container: textLayerEl,
        viewport,
      });
      session.setTextLayer(layer);
      await layer.render();
      if (cancelled || !session.isCurrent(renderId)) return;
      setPainted(true);
    })().catch((err: unknown) => {
      if (cancelled || !session.isCurrent(renderId)) return;
      const name = err && typeof err === "object" && "name" in err ? String(err.name) : "";
      if (name === "RenderingCancelledException") return;
      setError("This page could not be drawn.");
    });

    return () => {
      cancelled = true;
      session.cancelRender();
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

  const loading = shouldShowPdfLoading(painted, error);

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
          <span className="text-muted">/ {pdfPageCountLabel(pageCount, ready)}</span>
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
            onClick={() => {
              fitWidthRef.current = false;
              setFitWidth(false);
              setScale((current) => Math.max(0.4, Number((current - 0.15).toFixed(2))));
            }}
            aria-label="Zoom out"
          >
            −
          </button>
          <span className="w-12 text-center text-muted">{Math.round(scale * 100)}%</span>
          <button
            type="button"
            className="rounded-md px-2 py-1 hover:bg-sheet"
            onClick={() => {
              fitWidthRef.current = false;
              setFitWidth(false);
              setScale((current) => Math.min(2.5, Number((current + 0.15).toFixed(2))));
            }}
            aria-label="Zoom in"
          >
            +
          </button>
        </div>
      </div>
      <div ref={scrollRef} onMouseUp={onMouseUp} className="relative min-h-0 flex-1 overflow-auto">
        {error ? <p className="p-6 text-sm text-clay">{error}</p> : null}
        {loading ? (
          <div className="grid min-h-[24rem] place-items-center px-6 text-sm text-muted" role="status">
            Opening the PDF…
          </div>
        ) : null}
        <div className={`mx-auto my-6 w-fit max-w-full shadow-sheet ${painted ? "" : "pointer-events-none absolute opacity-0"}`}>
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
