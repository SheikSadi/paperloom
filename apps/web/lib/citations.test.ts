import assert from "node:assert/strict";
import test from "node:test";
import { parseCitation, splitCitations } from "./citations";
import { safeHref } from "./safe-url";

test("parses single, list, and range citations", () => {
  assert.deepEqual(parseCitation("[p. 5]"), [{ label: "p. 5", page: 5 }]);
  assert.deepEqual(parseCitation("(p. 5)"), [{ label: "p. 5", page: 5 }]);
  assert.deepEqual(parseCitation("[pp. 3-4]"), [{ label: "pp. 3–4", page: 3 }]);
  assert.deepEqual(parseCitation("[pp. 3–4]"), [{ label: "pp. 3–4", page: 3 }]);
  assert.deepEqual(parseCitation("(pp. 3-4)"), [{ label: "pp. 3–4", page: 3 }]);
  assert.deepEqual(parseCitation("[p. 1, p. 2]"), [
    { label: "p. 1", page: 1 },
    { label: "p. 2", page: 2 },
  ]);
  assert.deepEqual(parseCitation("[pp. 1, 3, 5]"), [
    { label: "p. 1", page: 1 },
    { label: "p. 3", page: 3 },
    { label: "p. 5", page: 5 },
  ]);
});

test("out-of-range citations stay plain text", () => {
  assert.equal(parseCitation("[p. 9]", 3), null);
  assert.equal(parseCitation("[p. 0]", 3), null);
  assert.deepEqual(parseCitation("[p. 2]", 3), [{ label: "p. 2", page: 2 }]);
  const split = splitCitations("See [p. 2] and [p. 9].", 3);
  assert.deepEqual(
    split.map((segment) => (segment.type === "cite" ? segment.label : segment.value)),
    ["See ", "p. 2", " and [p. 9]."],
  );
});

test("leaves ordinary brackets and incomplete citations alone", () => {
  assert.equal(parseCitation("[see 5]"), null);
  assert.equal(parseCitation("(2020)"), null);
  assert.equal(parseCitation("[p. ]"), null);
  assert.equal(parseCitation("[p. 5"), null);
  assert.equal(parseCitation("[pp. 5-3]"), null);
  assert.equal(parseCitation("[pp. 5–3]"), null);
  const split = splitCitations("See [p. 5] and [note] plus [p. 1, p. 2].");
  assert.deepEqual(
    split.map((segment) => (segment.type === "cite" ? segment.label : segment.value)),
    ["See ", "p. 5", " and [note] plus ", "p. 1", "p. 2", "."],
  );
});

test("safeHref allows http(s) and mail links only", () => {
  assert.equal(safeHref("https://arxiv.org/abs/1"), "https://arxiv.org/abs/1");
  assert.equal(safeHref("javascript:alert(1)"), null);
  assert.equal(safeHref("data:text/html,hi"), null);
});
