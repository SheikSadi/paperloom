import pymupdf
import pytest
from httpx import ASGITransport, AsyncClient

from app.config import Settings
from app.main import create_app


def _pdf() -> bytes:
    document = pymupdf.open()
    page = document.new_page()
    page.insert_text((72, 72), "Local mode keeps the PDF on disk.", fontsize=12)
    data = document.tobytes()
    document.close()
    return data


@pytest.mark.asyncio
async def test_upload_settings_and_blocked_smoke(tmp_path) -> None:
    app = create_app(Settings(storage="local", data_dir=tmp_path))
    async with app.router.lifespan_context(app):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            health = await client.get("/health")
            assert health.json()["storage"] == "local"
            healthz = await client.get("/healthz")
            assert healthz.status_code == 200
            assert healthz.json()["ok"] is True

            uploaded = await client.post(
                "/api/papers/upload",
                files={"file": ("note.pdf", _pdf(), "application/pdf")},
            )
            assert uploaded.status_code == 200
            paper = uploaded.json()
            assert paper["title"]
            assert paper["page_count"] == 1

            pdf = await client.get(f"/api/papers/{paper['id']}/pdf")
            assert pdf.status_code == 200
            assert pdf.content.startswith(b"%PDF")

            saved = await client.put(
                "/api/settings",
                json={
                    "base_url": "https://api.openai.com/v1",
                    "model": "gpt-test",
                    "api_key": "sk-supersecretvalue1234",
                    "exa_api_key": "exa-secret-value",
                },
            )
            assert saved.status_code == 200
            body = saved.json()
            assert body["has_api_key"] is True
            assert body["api_key_hint"] == "••••1234"
            assert "sk-supersecretvalue1234" not in saved.text
            assert body["billing_enabled"] is False
            assert body["storage"] == "local"

            blocked = await client.post(
                "/api/settings/smoke-test",
                json={"base_url": "http://169.254.169.254/", "model": "gpt-test"},
            )
            assert blocked.status_code == 200
            assert blocked.json()["ok"] is False
            assert blocked.json()["method"] == "ssrf"

            webhook = await client.post("/api/billing/polar/webhook", content=b"{}")
            assert webhook.status_code == 503
            assert "POLAR_WEBHOOK_SECRET" in webhook.json()["detail"]

            bangla = await client.post(
                "/api/papers/upload",
                files={"file": ("গবেষণা.pdf", _pdf(), "application/pdf")},
            )
            assert bangla.status_code == 200
            pdf_response = await client.get(f"/api/papers/{bangla.json()['id']}/pdf")
            assert pdf_response.status_code == 200
            disposition = pdf_response.headers["content-disposition"]
            assert "filename*=UTF-8''" in disposition
            assert "গবেষণা" not in disposition.split("filename*=")[0]
            span = await client.get(f"/api/papers/{bangla.json()['id']}/pages?start=1&end=40")
            assert span.status_code == 400
