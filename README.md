# PaperLoom

An open-source research paper reader. The PDF stays on the left. A ReAct assistant on the right searches the paper, reads pages, and cites them as `[p. N]`. Those citations jump the viewer.

Milestone 1 runs entirely on your machine with `STORAGE=local`. No GCP project, no billing account, and no cloud SDK is imported. The same process is shaped to deploy later as two stateless Cloud Run services in `sheiksadi-dev` (`us-central1`) at `research.ai4pbd.com`.

This repository is not published through Grok Build. Hosting is Cloud Run.

## Quickstart

```bash
docker compose up --build
```

Open http://localhost:3000. Compose publishes both ports on `127.0.0.1` only. The API listens on http://localhost:8000. PDFs and the SQLite database live in the `paperloom-data` volume (`/app/data` inside the API container, mode `0700`, database mode `0600`).

Optional keys (`OPENAI_API_KEY`, `EXA_API_KEY`, `X_BEARER_TOKEN`) can be set in a `.env` file next to the compose file, or saved later from **Settings**. See `.env.example`.

### Without Docker

```bash
# API — Python 3.12
cd apps/api
uv sync --all-groups
STORAGE=local DATA_DIR=./data uv run uvicorn app.main:app --reload --port 8000

# Web — from apps/web, in another shell
pnpm install
API_URL=http://localhost:8000 pnpm dev
```

`uv` installs from `pyproject.toml`. `pnpm install` copies the pdf.js worker into `public/`.

## What you can do

- Paste an arXiv id or URL (`arxiv.org/abs/…`, `arxiv.org/pdf/…`, `alphaxiv.org/…`) or search arXiv.
- Drop a PDF (50 MB limit). Text is extracted per page with PyMuPDF and indexed in SQLite FTS5.
- Highlight a passage and choose **Ask PaperLoom**. The quote is attached to the next message.
- Watch the assistant call `search_paper`, `get_paper_pages`, `web_search`, and `x_search`. Click `[p. N]` to move the PDF.
- Save an OpenAI-compatible `base_url`, `api_key`, and `model`. **Run smoke test** checks `GET /models`, then a one-token completion. Private, loopback, and link-local addresses (including `169.254.169.254`) are refused before any request. API keys are not logged.

`web_search` uses the Exa API. `x_search` uses X API v2 recent search and caches results for six hours per paper. If a key is missing, the tool result says so in plain language.

## Architecture

```text
browser
  └─ apps/web   Next.js 15 (App Router)
        └─ /api/* proxy
              └─ apps/api   FastAPI
                    ├─ adapters   Store, BlobCache, KeyVault, BillingLedger
                    ├─ papers     arXiv fetch, PyMuPDF, page chunks
                    └─ agent      stateless ReAct loop, SSE
```

`STORAGE=local` wires:

| Adapter | Local behavior |
| --- | --- |
| `Store` | SQLite at `./data/paperloom.db` (papers, pages, FTS5 chunks, optional cosine, threads, messages, cache) |
| `BlobCache` | `./data/papers/{paper_id}/paper.pdf` |
| `KeyVault` | SQLite settings, then `.env` / process environment |
| `BillingLedger` | `NoOpBillingLedger` — unlimited local usage, in-memory summary for Settings |

`STORAGE=gcp` uses Firestore, a shared GCS paper cache, and Cloud KMS envelope encryption. Google client libraries are imported only inside those methods, and only after the factory selects GCP. `STORAGE=local` does not import them and does not require Google sign-in. On Cloud Run the web service sends a Google identity token to the API and a short-lived HMAC user assertion (`X-PaperLoom-User-Token`) so every Firestore read is scoped to the signed-in uid. Gemini 2.5 Flash and Pro are the managed models; an OpenAI-compatible base URL still works as bring-your-own.

The assistant loop is stateless: each request loads the thread from the store, streams Server-Sent Events (`tool_start`, `tool_result`, `token`, `citations`, `done`, `error`), and exits. Local mode still refuses `provider=gemini`. The hosted desk calls Vertex Gemini and records `input_tokens` and `output_tokens`.

```mermaid
flowchart LR
  web[Next.js web]
  api[FastAPI]
  sqlite[(SQLite + files)]
  llm[OpenAI-compatible API]
  exa[Exa]
  x[X API v2]
  web --> api
  api --> sqlite
  api --> llm
  api --> exa
  api --> x
```

## Tests

```bash
cd apps/api && uv run pytest
cd apps/web && pnpm typecheck && pnpm build
```

The API suite covers arXiv id normalization, PyMuPDF extraction and chunking, the SSRF guard, SQLite search, the ReAct tool loop with a fake model client, and an upload through the ASGI app.

## Cloud Run skeleton

`infra/terraform` is the Milestone 2 layout for project `sheiksadi-dev` in `us-central1`:

- Cloud Run `paperloom-web` and `paperloom-api`, `min_instances = 0`, both with a 300s timeout so SSE is not cut off. The API is invoked by the web service account, not `allUsers`.
- Firestore Native mode
- a private GCS bucket for the paper cache
- a Cloud KMS key ring and `byok-envelope` key
- Secret Manager placeholders
- runtime service accounts limited to Firestore, that bucket, that key, and those secrets
- `infra/terraform/dns` — Cloudflare CNAME for `research.ai4pbd.com`, with `proxied = false` until Cloud Run finishes certificate issuance. Apply it only when a zone token exists.

Nothing in this milestone applies that stack. Local mode does not need it.

## Roadmap

See [PLAN.md](PLAN.md) for Milestones 1–4.

## License

MIT. Copyright 2026 Sadi.
