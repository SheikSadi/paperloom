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

- Firestore Native store for papers, pages, chunks, per-user threads, and usage events, with a vector index and an arXiv ingest lease.
- GCS blob cache on the Terraform bucket for the shared PDF and extracted Markdown.
- Cloud KMS envelope encryption: a data key wraps each BYOK secret with AES-256-GCM; Cloud KMS wraps the data key. The envelope lives on `users/{uid}`.
- Google sign-in on the web app and a short-lived HMAC user assertion to the API. Local mode does not require it.
- Managed Gemini (`gemini-3.8-flash`, `gemini-4-hydrogen`) on Vertex AI `global`, with token usage written to Firestore.
- `STORAGE=gcp` factory selects those adapters. Local mode stays free of Google client imports.
- Build and deploy the two Dockerfiles to Cloud Run in `sheiksadi-dev` / `us-central1` with `min_instances = 0`.
- Apply `infra/terraform`, then the Cloudflare CNAME module for `research.ai4pbd.com`.
- Confirm a cold start still serves `/health`, an upload, and a chat turn.

## Milestone 3 — Managed tier

The hosted desk, for people who do not bring a key. The code is in the tree. Do not apply Terraform or call live Polar, GCP, or Cloudflare from this milestone.

- Credit ledger on Firestore: reserve, reconcile, release, and idempotent grants. `STORAGE=local` keeps `NoOpBillingLedger`.
- Polar.sh Standard Webhooks and checkout, plus a bKash/Nagad pending-top-up adapter with admin approval.
- Quotas on top of the Firestore usage log. Gemini itself is already callable on the hosted desk.
- Keep BYOK available on the same deployment. Managed and BYOK must not share secret storage.

## Production deploy

`scripts/deploy-gcp.sh` builds the two images with Cloud Build and applies `infra/terraform` plus the Cloudflare module for `research.ai4pbd.com`. `STORAGE=local` stays the offline path. See the README for the exact commands. That apply is not part of CI.

## Milestone 4 — Library and reading tools

Features that sit on top of a paper that is already ingested.

- Collections and tags.
- Saved highlights, separate from the one-shot "Ask PaperLoom" quote.
- A thread that can name more than one paper, with citations that say which paper and page.
- Share a read-only link to a local or hosted paper without handing over the model key.

Milestones 2–4 do not change the Milestone 1 promise: `STORAGE=local` keeps working offline from GCP, with the no-op ledger and the `.env` key fallback.
