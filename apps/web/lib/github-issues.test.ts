import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import test from "node:test";
import {
  APP_VERSION,
  deskModeLabel,
  GITHUB_REPO,
  githubNewIssueUrl,
  ISSUE_TEMPLATES,
  SECURITY_POLICY_URL,
} from "./github-issues";

const TEMPLATE_DIR = join(process.cwd(), "../../.github/ISSUE_TEMPLATE");

test("desk mode labels distinguish hosted and local storage", () => {
  assert.equal(deskModeLabel("gcp"), "Hosted desk");
  assert.equal(deskModeLabel("local"), "Local desk (STORAGE=local)");
  assert.equal(deskModeLabel(undefined), "Local desk (STORAGE=local)");
});

test("new-issue URLs select the matching template and prefill only safe context", () => {
  for (const kind of ["bug", "feature", "question"] as const) {
    const hosted = new URL(githubNewIssueUrl({ kind, storage: "gcp" }));
    const local = new URL(githubNewIssueUrl({ kind, storage: "local" }));

    assert.equal(hosted.origin + hosted.pathname, `https://github.com/${GITHUB_REPO}/issues/new`);
    assert.equal(hosted.searchParams.get("template"), ISSUE_TEMPLATES[kind]);
    assert.equal(hosted.searchParams.get("desk-mode"), "Hosted desk");
    assert.equal(hosted.searchParams.get("app-version"), APP_VERSION);
    assert.equal(local.searchParams.get("desk-mode"), "Local desk (STORAGE=local)");

    for (const url of [hosted, local]) {
      const text = url.toString();
      assert.equal(text.includes("@"), false);
      assert.equal(/api[_-]?key|token|secret|password/i.test(text), false);
      assert.equal(url.searchParams.has("body"), false);
      assert.equal(url.searchParams.has("email"), false);
    }
  }
});

test("security reports point at the private policy, not a public issue form", () => {
  assert.equal(SECURITY_POLICY_URL, `https://github.com/${GITHUB_REPO}/blob/main/SECURITY.md`);
});

test("issue templates ask for useful context and warn against secrets", () => {
  const files = ["bug_report.yml", "feature_request.yml", "question.yml", "config.yml"];
  for (const file of files) {
    const text = readFileSync(join(TEMPLATE_DIR, file), "utf8");
    assert.equal(text.includes("SheikSadi/paperloom") || file !== "config.yml", true);
    assert.equal(/api[_-]?key\s*[:=]\s*\S+/i.test(text), false);
  }

  const bug = readFileSync(join(TEMPLATE_DIR, "bug_report.yml"), "utf8");
  assert.match(bug, /id: steps/);
  assert.match(bug, /id: expected/);
  assert.match(bug, /id: desk-mode/);
  assert.match(bug, /id: browser/);
  assert.match(bug, /id: app-version/);
  assert.match(bug, /Do not paste API keys/);
  assert.match(bug, /STORAGE=local/);

  const feature = readFileSync(join(TEMPLATE_DIR, "feature_request.yml"), "utf8");
  assert.match(feature, /id: problem/);
  assert.match(feature, /id: proposal/);
  assert.match(feature, /id: desk-mode/);

  const question = readFileSync(join(TEMPLATE_DIR, "question.yml"), "utf8");
  assert.match(question, /id: question/);
  assert.match(question, /labels: \["question"\]/);

  const config = readFileSync(join(TEMPLATE_DIR, "config.yml"), "utf8");
  assert.match(config, /blank_issues_enabled: false/);
  assert.match(config, /SECURITY\.md/);
  assert.match(config, /Do not open a public GitHub issue/);
});
