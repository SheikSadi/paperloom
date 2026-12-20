import assert from "node:assert/strict";
import test from "node:test";
import { renderToStaticMarkup } from "react-dom/server";
import { FeedbackMenu } from "./FeedbackMenu";
import { SessionProvider } from "./SessionProvider";
import { TopBar } from "./TopBar";

function renderMenu(storage: "local" | "gcp") {
  return renderToStaticMarkup(
    <SessionProvider initial={{ storage, user: storage === "gcp" ? { uid: "u1", email: "secret@example.com", name: "Ada" } : null }}>
      <FeedbackMenu />
    </SessionProvider>,
  );
}

test("feedback menu links out to GitHub issue templates in a new tab", () => {
  const html = renderMenu("local");
  assert.match(html, /Feedback/);
  assert.match(html, /min-h-11/);
  assert.match(html, /max-w-\[calc\(100vw-1.5rem\)\]/);
  assert.match(html, /text-left/);
  assert.match(html, /Report a bug/);
  assert.match(html, /Request a feature/);
  assert.match(html, /Ask a question/);
  assert.match(html, /https:\/\/github.com\/SheikSadi\/paperloom\/issues\/new\?/);
  assert.match(html, /template=bug_report.yml/);
  assert.match(html, /template=feature_request.yml/);
  assert.match(html, /template=question.yml/);
  assert.match(html, /target="_blank"/);
  assert.match(html, /rel="noopener noreferrer"/);
  assert.match(html, /SECURITY.md/);
  assert.match(html, /Do not paste API keys/);
});

test("local feedback links prefill local desk mode and omit account details", () => {
  const html = renderMenu("local");
  assert.match(html, /desk-mode=Local\+desk\+%28STORAGE%3Dlocal%29/);
  assert.match(html, /app-version=0.1.0/);
  assert.equal(html.includes("secret@example.com"), false);
  assert.equal(html.includes("Ada"), false);
});

test("hosted feedback links prefill hosted desk mode without the signed-in email", () => {
  const html = renderMenu("gcp");
  assert.match(html, /desk-mode=Hosted\+desk/);
  assert.equal(html.includes("secret@example.com"), false);
});

test("top bar keeps Feedback available without a sign-in control in local mode", () => {
  const html = renderToStaticMarkup(
    <SessionProvider initial={{ storage: "local", user: null }}>
      <TopBar />
    </SessionProvider>,
  );
  assert.match(html, /Feedback/);
  assert.match(html, /Settings/);
  assert.match(html, /min-h-11/);
  assert.equal(html.includes("/api/auth/google/start"), false);
  assert.equal(html.includes(">Sign in<"), false);
  assert.match(html, /template=bug_report.yml/);
});
