import assert from "node:assert/strict";
import test from "node:test";
import { createPdfLoadSession, pdfPageCountLabel, shouldShowPdfLoading } from "./pdf-load";

test("a stale pdf.js render is cancelled when a newer load begins", () => {
  const session = createPdfLoadSession();
  let cancelled = 0;
  const first = session.begin();
  session.setRenderTask({
    cancel() {
      cancelled += 1;
    },
  });
  const second = session.begin();
  assert.equal(cancelled, 1);
  assert.equal(session.isCurrent(first), false);
  assert.equal(session.isCurrent(second), true);
});

test("the reader shows a loading state instead of a blank page count", () => {
  assert.equal(pdfPageCountLabel(0, false), "–");
  assert.equal(pdfPageCountLabel(37, true), "37");
  assert.equal(shouldShowPdfLoading(false, null), true);
  assert.equal(shouldShowPdfLoading(true, null), false);
  assert.equal(shouldShowPdfLoading(false, "The PDF could not be opened."), false);
});
