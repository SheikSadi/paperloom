import assert from "node:assert/strict";
import test from "node:test";
import { renderToStaticMarkup } from "react-dom/server";
import { PersonalizationToggle } from "./PersonalizationToggle";
import { QuestionPills } from "./QuestionPills";

test("question pills wrap as buttons with an accessible group label", () => {
  const html = renderToStaticMarkup(
    <QuestionPills
      questions={["What is the training objective?", "How is attention computed?"]}
      label="Suggested questions"
      onPick={() => undefined}
    />,
  );
  assert.match(html, /role="group"/);
  assert.match(html, /aria-label="Suggested questions"/);
  assert.match(html, /question-pills/);
  assert.match(html, /question-pill/);
  assert.match(html, /What is the training objective\?/);
  assert.equal((html.match(/<button/g) ?? []).length, 2);
});

test("personalization toggle is a labeled switch", () => {
  const html = renderToStaticMarkup(
    <PersonalizationToggle enabled onChange={() => undefined} />,
  );
  assert.match(html, /role="switch"/);
  assert.match(html, /Personalization/);
  assert.match(html, /personalization-toggle/);
  assert.match(html, /checked/);
});
