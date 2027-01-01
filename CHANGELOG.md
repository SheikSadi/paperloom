# Changelog

All notable user-facing changes to PaperLoom are documented here. Newest first.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).
Each entry names the GitHub pull request that landed the change.

Full history: [commits on main](https://github.com/SheikSadi/paperloom/commits/main) · [pull requests](https://github.com/SheikSadi/paperloom/pulls?q=is%3Apr)

## 2027-01-01

### Step-limit pause and Continue

If a research turn uses its steps without a finished answer, the assistant keeps the tool work and says it paused. Continue resumes from that saved progress instead of starting over or leaving a blank reply.

- Pull request: [#19](https://github.com/SheikSadi/paperloom/pull/19)

## 2026-12-30

### Reader audit fixes and a public changelog

Suggested-question pills now show complete questions, or none at all, instead of JSON fragments. The reader composer, mobile PDF, and mobile header fit small screens. Settings `#memory` scrolls to the memory section. This page is the public changelog. Hosted Gemini 3.8 Flash usage is metered at the Vertex AI Global rates for the time of the call: $0.75 input and $3.75 output per 1M tokens through 31 December 2026, then $1.50 and $7.50 from 1 January 2027. Source: https://cloud.google.com/vertex-ai/generative-ai/pricing. A free chat turn now reserves only what the remaining free budget can cover, so readers can keep asking until that budget is too small for a short turn. The last step of a turn answers from the pages already loaded instead of stopping on another tool call. If a turn hits its step limit or length limit, the reply says so. If another request is still using the free budget, the desk asks you to retry in a moment.

- Pull request: [#20](https://github.com/SheikSadi/paperloom/pull/20)

## 2026-12-20

### Link previews for the hosted desk

Pasted `https://research.ai4pbd.com` links now show a PaperLoom preview card with the title and a generated thumbnail. The preview is public, so a crawler does not need to sign in.

- Pull request: [#17](https://github.com/SheikSadi/paperloom/pull/17)

### Research memory, personalization, and question pills

Each reader can keep a Markdown memory of interests, background, and goals. A new chat offers three suggested questions, and each answer offers two follow-ups. Personalization can be turned off in the sidebar or Settings.

- Pull request: [#18](https://github.com/SheikSadi/paperloom/pull/18)

### Feedback menu and GitHub issue forms

The desk, Settings, and reader now have a Feedback menu. Bug reports, feature requests, and questions open the matching GitHub issue form. Security reports stay on the private policy page.

- Pull request: [#16](https://github.com/SheikSadi/paperloom/pull/16)

### Copy buttons under assistant answers

A finished answer can be copied as Markdown, as a rendered image, or as rich text. Citations stay with the copied answer. Streaming answers hide the buttons until they finish.

- Pull request: [#15](https://github.com/SheikSadi/paperloom/pull/15)

## 2026-12-19

### Admin alerts for bKash and Nagad top-ups

A pending Bangladesh top-up now notifies admins on Slack and email with a Confirm & Credit action. Opening the email link only shows a review page; crediting still needs a confirm step.

- Pull request: [#14](https://github.com/SheikSadi/paperloom/pull/14)

### Buy more credits

Readers can buy credit packs with Polar.sh, or submit a bKash / Nagad top-up. A paid credit balance lifts the free managed-AI cap. The reader and Settings both offer Buy more credits.

- Pull request: [#13](https://github.com/SheikSadi/paperloom/pull/13)

### Managed Gemini spend holds

Managed Gemini turns can reserve and settle spend again. The hold records lived on an invalid Firestore path, so hosted chat failed closed with a 503.

- Pull request: [#12](https://github.com/SheikSadi/paperloom/pull/12)

### Hard $1 managed cap and local Ollama support

Hosted Vertex / Gemini spend is capped at $1.00 and blocked at $0.90 when the account has no paid credits. Local desks can talk to Ollama or another OpenAI-compatible server through the official OpenAI SDK.

- Pull request: [#11](https://github.com/SheikSadi/paperloom/pull/11)

### Markdown, math, and safer logs

Assistant answers render Markdown and KaTeX math. Citation chips cover more page forms. Logs also redact Google API keys.

- Pull request: [#10](https://github.com/SheikSadi/paperloom/pull/10)

### Gemini tool-calling signatures

Hosted Gemini tool calls keep the thought signature across turns, so a follow-up model call no longer fails after the assistant uses a tool.

- Pull request: [#9](https://github.com/SheikSadi/paperloom/pull/9)

### Hosted Gemini models and reader fixes

The hosted desk uses Gemini 3.8 Flash and Gemini 4 Hydrogen on Vertex AI global. New hosted accounts default to managed Gemini. The PDF reader no longer hangs on first open, and Settings no longer flashes local-desk copy.

- Pull request: [#8](https://github.com/SheikSadi/paperloom/pull/8)

### Hosted sign-in fixes

Google sign-in trims secret whitespace, logs only safe callback errors, and shows a dismissible error on the desk.

- Pull request: [#7](https://github.com/SheikSadi/paperloom/pull/7)

### Firestore vector index

Terraform now declares the chunk embedding index in the order Firestore stores it, so apply no longer tries to replace an index that already exists.

- Pull request: [#6](https://github.com/SheikSadi/paperloom/pull/6)

### Pinned pnpm version

Docker, CI, and local installs use pnpm 10.34.10, so a newer pnpm release cannot break the web image build.

- Pull request: [#5](https://github.com/SheikSadi/paperloom/pull/5)

## 2026-12-18

### Production deploy readiness

The repo can build Cloud Run images and apply the GCP and DNS stacks for `research.ai4pbd.com`. Nothing in that change applied the live stack by itself.

- Pull request: [#4](https://github.com/SheikSadi/paperloom/pull/4)

### Credits, Polar billing, and usage

The hosted desk meters managed turns, keeps a credit ledger, and shows usage in Settings. Local mode stays unlimited and does not call payment providers.

- Pull request: [#3](https://github.com/SheikSadi/paperloom/pull/3)

### Hosted desk with Google sign-in and managed Gemini

`STORAGE=gcp` runs the hosted desk with Google sign-in, Firestore, and managed Gemini. Local mode still needs no Google SDK and no sign-in.

- Pull request: [#2](https://github.com/SheikSadi/paperloom/pull/2)

### Local paper reader

The first PaperLoom desk: open an arXiv paper or a PDF, read it on the left, and ask a ReAct assistant that cites pages as `[p. N]`. Local mode runs with Docker Compose and SQLite.

- Pull request: [#1](https://github.com/SheikSadi/paperloom/pull/1)
