"""Hosted desks default to managed Gemini. Local desks stay OpenAI-compatible."""

import pytest
from httpx import ASGITransport, AsyncClient

from app.config import Settings
from app.factory import build_services
from app.main import create_app
from app.security.internal_auth import sign_user_token
from app.settings.defaults import default_provider_for, resolve_model, resolve_provider


def test_default_provider_follows_storage() -> None:
    assert default_provider_for("local") == "openai"
    assert default_provider_for("gcp") == "gemini"
    assert resolve_provider(None, "local") == "openai"
    assert resolve_provider(None, "gcp") == "gemini"
    assert resolve_provider("openai", "gcp") == "openai"
    settings = Settings()
    assert resolve_model(None, provider="openai", settings=settings) == "gpt-4o-mini"
    assert resolve_model(None, provider="gemini", settings=settings) == "gemini-3.8-flash"
    assert resolve_model("gemini-2.5-flash", provider="gemini", settings=settings) == "gemini-3.8-flash"
    assert resolve_model("gemini-3.1-pro-preview", provider="gemini", settings=settings) == "gemini-4-hydrogen"


@pytest.mark.asyncio
async def test_local_settings_default_to_openai_compatible(tmp_path) -> None:
    app = create_app(Settings(storage="local", data_dir=tmp_path))
    async with app.router.lifespan_context(app):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            view = await client.get("/api/settings")
            assert view.status_code == 200
            body = view.json()
            assert body["storage"] == "local"
            assert body["provider"] == "openai"
            assert body["model"] == "gpt-4o-mini"


@pytest.mark.asyncio
async def test_hosted_settings_default_to_managed_gemini(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    settings = Settings(
        storage="gcp",
        data_dir=tmp_path,
        internal_auth_secret="test-secret",
        gcs_bucket="papers",
        kms_key="projects/sheiksadi-dev/locations/us-central1/keyRings/paperloom/cryptoKeys/byok-envelope",
    )

    async def fake_build(given: Settings):
        services = await build_services(Settings(storage="local", data_dir=tmp_path))
        services.settings = given
        services.billing_enabled = True
        return services

    monkeypatch.setattr("app.main.build_services", fake_build)
    app = create_app(settings)
    headers = {"X-PaperLoom-User-Token": sign_user_token("test-secret", "user-a", "a@example.com")}
    async with app.router.lifespan_context(app):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            view = await client.get("/api/settings", headers=headers)
            assert view.status_code == 200
            body = view.json()
            assert body["storage"] == "gcp"
            assert body["provider"] == "gemini"
            assert body["model"] == "gemini-3.8-flash"

            saved = await client.put(
                "/api/settings",
                headers=headers,
                json={"provider": "gemini", "model": "gemini-2.5-pro"},
            )
            assert saved.status_code == 200
            assert saved.json()["model"] == "gemini-4-hydrogen"

            stale = await client.put(
                "/api/settings",
                headers=headers,
                json={"provider": "gemini", "model": "gemini-3-flash-preview"},
            )
            assert stale.json()["model"] == "gemini-3.8-flash"
