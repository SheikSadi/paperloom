export type CancelableTask = {
  cancel: () => void;
};

/** Tracks the in-flight pdf.js load/render so StrictMode remounts cannot overlap. */
export function createPdfLoadSession() {
  let generation = 0;
  let renderTask: CancelableTask | null = null;
  let textLayer: CancelableTask | null = null;

  return {
    begin(): number {
      generation += 1;
      this.cancelRender();
      return generation;
    },
    isCurrent(id: number): boolean {
      return id === generation;
    },
    setRenderTask(task: CancelableTask | null) {
      renderTask = task;
    },
    setTextLayer(layer: CancelableTask | null) {
      textLayer = layer;
    },
    cancelRender() {
      try {
        renderTask?.cancel();
      } catch {
        /* pdf.js throws if the task already finished */
      }
      try {
        textLayer?.cancel();
      } catch {
        /* same as render cancel */
      }
      renderTask = null;
      textLayer = null;
    },
  };
}

export function pdfPageCountLabel(pageCount: number, ready: boolean): string {
  if (!ready || pageCount < 1) return "–";
  return String(pageCount);
}

export function shouldShowPdfLoading(painted: boolean, error: string | null): boolean {
  return !painted && !error;
}
