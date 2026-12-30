import assert from "node:assert/strict";
import test from "node:test";
import { loadChangelog, parseChangelog } from "./changelog";

test("parseChangelog reads dated entries newest first", () => {
  const entries = parseChangelog(`# Changelog

## 2026-12-30

### Reader fixes

Pills show real questions.

- Pull request: [#20](https://github.com/SheikSadi/paperloom/pull/20)

## 2026-12-18

### Local paper reader

The first desk.

- Pull request: [#1](https://github.com/SheikSadi/paperloom/pull/1)
`);
  assert.equal(entries.length, 2);
  assert.equal(entries[0]?.date, "2026-12-30");
  assert.equal(entries[0]?.title, "Reader fixes");
  assert.equal(entries[0]?.href, "https://github.com/SheikSadi/paperloom/pull/20");
  assert.equal(entries[1]?.label, "PR #1");
  assert.match(entries[0]?.summary ?? "", /Pills show real questions/);
});

test("repo changelog includes merged pull requests 1 through 18", () => {
  const entries = loadChangelog();
  const labels = entries.map((entry) => entry.label);
  for (let number = 1; number <= 18; number += 1) {
    assert.equal(labels.includes(`PR #${number}`), true, `missing PR #${number}`);
  }
  assert.equal(labels.includes("PR #19"), false);
  assert.equal(entries[0]?.date, "2026-12-30");
});
