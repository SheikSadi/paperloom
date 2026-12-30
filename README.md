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

### Run locally with Ollama

`STORAGE=local` talks to any OpenAI-schema server through the official OpenAI SDK. Point the desk at Ollama and leave the key blank:

```bash
# Host process
OPENAI_BASE_URL=http://localhost:11434/v1 OPENAI_MODEL=llama3.2 OPENAI_API_KEY= \
  STORAGE=local DATA_DIR=./data uv run uvicorn app.main:app --reload --port 8000

# Docker Compose (Ollama on the host)
# OPENAI_BASE_URL=http://host.docker.internal:11434/v1
# OPENAI_MODEL=llama3.2
```

LM Studio, vLLM, LiteLLM, and OpenRouter work the same way: set `OPENAI_BASE_URL`, `OPENAI_MODEL`, and `OPENAI_API_KEY` when the server needs one. A blank local key is sent as the placeholder `ollama`. If the model rejects tool calling, PaperLoom retries the turn without tools. Loopback and private URLs are allowed only when `STORAGE=local`. Hosted BYOK still refuses localhost, RFC1918, and metadata addresses.

### Without Docker

```bash
# API — Python 3.12
cd apps/api
uv sync --all-groups
STORAGE=local DATA_DIR=./data uv run uvicorn app.main:app --reload --port 8000

# Web — from apps/web, in another shell
corepack enable
pnpm install
API_URL=http://localhost:8000 pnpm dev
```

`uv` installs from `pyproject.toml`. `apps/web/package.json` pins `packageManager` to `pnpm@10.34.10`; Corepack activates that version. `pnpm install` copies the pdf.js worker into `public/`.

## What you can do

- Paste an arXiv id or URL (`arxiv.org/abs/…`, `arxiv.org/pdf/…`, `alphaxiv.org/…`) or search arXiv.
- Drop a PDF (50 MB limit). Text is extracted per page with PyMuPDF and indexed in SQLite FTS5.
- Highlight a passage and choose **Ask PaperLoom**. The quote is attached to the next message.
- Watch the assistant call `search_paper`, `get_paper_pages`, `web_search`, `x_search`, and `update_user_memory`. Click `[p. N]` to move the PDF.
- Keep a Markdown memory of research interests, background, and goals. Edit it in **Settings**. On a new thread the sidebar offers three suggested questions from that memory and the paper's first page; after each answer it offers two follow-ups. Tap a pill to send it. Turn **Personalization** off in the sidebar or Settings to skip suggestion calls, memory injection, and assistant memory updates. Chat still works. On the hosted desk those extra model calls go through the credit ledger and the `$1` managed spend cap. They do not consume a daily free chat turn, but they are refused when that quota is already exhausted and the account has no credits. `STORAGE=local` has no sign-in, so memory belongs to the install. Saving memory does not change the personalization toggle. Concurrent memory edits are rejected until the latest revision is loaded.
- Save an OpenAI-compatible `base_url`, `api_key`, and `model`. **Run smoke test** checks `GET /models`, then a one-token completion. On the hosted desk, private, loopback, and link-local addresses (including `169.254.169.254`) are refused before any request. Local desks may use Ollama on `localhost` or `host.docker.internal`. API keys are not logged.
- The hosted desk caps free managed Vertex / Gemini spend at `$1.00` and hard-blocks at 90% (`$0.90`) when the account has `$0` paid credits, per account and across all accounts. A positive paid credit balance lifts that free-tier ceiling so later turns settle against purchased credits. Bring-your-own keys and `STORAGE=local` are not blocked by that ceiling. Buy credits from Settings with Polar.sh (card / Apple Pay) or bKash / Nagad.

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
| `Store` | SQLite at `./data/paperloom.db` (papers, pages, FTS5 chunks, optional cosine, threads, messages, cache, desk memory) |
| `BlobCache` | `./data/papers/{paper_id}/paper.pdf` |
| `KeyVault` | SQLite settings, then `.env` / process environment |
| `BillingLedger` | `NoOpBillingLedger` — unlimited local usage, in-memory summary for Settings |

`STORAGE=gcp` uses Firestore, a shared GCS paper cache, and Cloud KMS envelope encryption. Google client libraries are imported only inside those methods, and only after the factory selects GCP. `STORAGE=local` does not import them and does not require Google sign-in. On Cloud Run the web service sends a Google identity token to the API and a short-lived HMAC user assertion (`X-PaperLoom-User-Token`) so every Firestore read is scoped to the signed-in uid. Memory lives at `users/{uid}/memory/profile` on the hosted desk and in the local `user_memory` table for the single local install. Gemini 3.8 Flash and Gemini 4 Hydrogen are the managed models on Vertex AI `global`; an OpenAI-compatible base URL still works as bring-your-own.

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

## Feedback

Bug reports, feature requests, and questions go to [GitHub Issues](https://github.com/SheikSadi/paperloom/issues/new/choose). The desk **Feedback** menu opens the matching issue form. GitHub handles sign-in; PaperLoom does not use a GitHub App or GitHub OAuth. Do not paste API keys into an issue. Security reports belong in [SECURITY.md](SECURITY.md), not a public issue.

## Changelog

User-facing changes are listed in [CHANGELOG.md](CHANGELOG.md) and on the public `/changelog` page. Contributors should add an entry in the same pull request. See [CONTRIBUTING.md](CONTRIBUTING.md).

## Tests

```bash
cd apps/api && uv run pytest
cd apps/web && pnpm test && pnpm typecheck && pnpm build
```

The API suite covers arXiv id normalization, PyMuPDF extraction and chunking, the SSRF guard, SQLite search, the ReAct tool loop with a fake model client, and an upload through the ASGI app.

## Self-hosted

`docker compose up --build` is the whole local install. `STORAGE=local` uses SQLite and the `paperloom-data` volume. It does not call GCP, and it does not import a Google client library. Optional keys live in `.env` (see `.env.example`) or in Settings.

## GCP Cloud Run

The hosted desk is project `sheiksadi-dev`, region `us-central1`, hostname `research.ai4pbd.com`. Apply it with `scripts/deploy-gcp.sh` after `gcloud auth` can manage that project. The script does not apply anything until you run it.

What the script does:

1. Applies `infra/terraform/bootstrap`, which creates a private versioned state bucket (`sheiksadi-dev-paperloom-tfstate`). `paperloom-api` and `paperloom-web` are not members of that bucket.
2. Initializes the GCS backend (`prefix=paperloom/gcp`) and applies the APIs, Artifact Registry, and the `paperloom-builder` service account. That account can push only to the `paperloom` repository, write logs, and administer `sheiksadi-dev-paperloom-cloudbuild-source`. It cannot read Terraform state.
3. Builds `apps/api` and `apps/web` with Cloud Build as `paperloom-builder`. Each image is tagged with the git SHA. Cloud Run is then pinned to that digest. The script stops if the git tree is dirty unless `ALLOW_DIRTY=1`.
4. Applies `infra/terraform` (Cloud Run, Firestore, the papers bucket, KMS, Secret Manager, and the `research.ai4pbd.com` domain mapping) and `infra/terraform/dns` (CNAME to `ghs.googlehosted.com`, `proxied = false`).

```bash
export TF_VAR_cloudflare_api_token="..."   # DNS edit on ai4pbd.com; not committed
export TF_VAR_cloudflare_zone_id="..."
# Comma-separated strings, not JSON arrays.
export TF_VAR_allowed_gemini_emails="biis.saadi@gmail.com"
export TF_VAR_admin_emails="biis.saadi@gmail.com"
./scripts/deploy-gcp.sh
```

`SKIP_DNS=1` stops after the GCP stack. `CLOUDFLARE_PROXIED=true` is available later; leave it false until Google has issued the managed certificate. Copy `infra/terraform/backend.hcl.example` and `infra/terraform/terraform.tfvars.example` if you init by hand. Do not commit `backend.hcl` or `terraform.tfvars`.

The first apply writes `replace-me` secret versions and then ignores `secret_data`. Rotate with `gcloud secrets versions add` so a later apply does not put the placeholder back. After DNS is serving, check:

```bash
curl -fsS https://research.ai4pbd.com/api/health
```

Register `https://research.ai4pbd.com/api/auth/google/callback` as the Google OAuth redirect, and `https://research.ai4pbd.com/api/billing/webhooks/polar` as the Polar webhook. The API itself is not public: `paperloom-web` calls it with a Google identity token. Verify the domain on the GCP project before the first domain-mapping apply if Cloud Run reports that it is not verified.

The stack is Cloud Run (`min_instances = 0`, 300s timeout), Firestore Native, a private papers bucket, a Cloud KMS envelope key, and Secret Manager. Nothing in CI applies it.

## Roadmap

See [PLAN.md](PLAN.md) for Milestones 1–4.

## License

MIT. Copyright 2026 Sadi.
