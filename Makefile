.PHONY: test api web

test:
	cd apps/api && uv run pytest

api:
	cd apps/api && uv run uvicorn app.main:app --reload --port 8000

web:
	cd apps/web && pnpm dev
