# PaperLoom plan

PaperLoom is a split-pane paper reader: PDF on the left, a ReAct assistant on the right. Local mode is the product. Cloud Run is a stateless deployment of the same process, not a second application.

## Milestone 1 — Local mode MVP

This milestone. One command (`docker compose up --build`) with `STORAGE=local` and no GCP SDK.

- Monorepo: `apps/web` (Next.js 15), `apps/api` (FastAPI, Python 3.12, uv), `infra/terraform`.
- Adapter protocols for `Store`, `BlobCache`, `KeyVault`, and `BillingLedger`.
- Working SQLite + filesystem adapters, including FTS5/BM25 and optional cosine similarity.
- arXiv ingest (id or `arxiv.org` / `alphaxiv.org` URL), 50 MB PDF cap, PyMuPDF page text, direct upload.
- Stateless ReAct loop over SSE with `get_paper_pages`, `search_paper`, `web_search` (Exa), and `x_search` (X API v2, 6-hour per-paper cache).
- BYOK settings and a smoke test that refuses loopback, RFC1918, and link-local addresses, including the metadata IP.
- Reader UI: resizable panes, pdf.js text layer, highlight-to-quote, clickable `[p. N]` citations.
- GCP and Polar types exist as stubs and are not imported in local mode.

## Milestone 2 — GCP adapters and Cloud Run

Turn the skeletons into the deployment at `research.ai4pbd.com` without changing the HTTP API.

- Firestore Native store for papers, pages, chunks, threads, and messages.
- GCS blob cache on the Terraform bucket.
- Cloud KMS envelope encryption: a data key wraps each BYOK secret with AES-GCM; Cloud KMS wraps the data key. Secret Manager holds the envelopes.
- `STORAGE=gcp` factory selects those adapters. Local mode stays free of Google client imports.
- Build and deploy the two Dockerfiles to Cloud Run in `sheiksadi-dev` / `us-central1` with `min_instances = 0`.
- Apply `infra/terraform`, then the Cloudflare CNAME module for `research.ai4pbd.com`.
- Confirm a cold start still serves `/health`, an upload, and a chat turn.

## Milestone 3 — Managed tier

The hosted desk, for people who do not bring a key.

- `PolarBillingLedger`: verify Polar.sh webhooks, record the plan, and meter agent turns. The webhook route is already mounted.
- Gemini managed provider behind `provider=gemini`, using the project in `us-central1`. The local loop already refuses that provider with an explicit message.
- Quotas and a small usage summary on the Settings page, which today shows the billing placeholder.
- Keep BYOK available on the same deployment. Managed and BYOK must not share secret storage.

## Milestone 4 — Library and reading tools

Features that sit on top of a paper that is already ingested.

- Collections and tags.
- Saved highlights, separate from the one-shot "Ask PaperLoom" quote.
- A thread that can name more than one paper, with citations that say which paper and page.
- Share a read-only link to a local or hosted paper without handing over the model key.

Milestones 2–4 do not change the Milestone 1 promise: `STORAGE=local` keeps working offline from GCP, with the no-op ledger and the `.env` key fallback.
