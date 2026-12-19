"""Signed BFF user assertions. Hosted routes reject a missing or forged token."""

import hashlib
import hmac

import pytest
from httpx import ASGITransport, AsyncClient

from app.config import Settings
from app.factory import build_services
from app.main import create_app
from app.security.identity import UID_PATTERN, AuthRequired, current_uid, require_uid
from app.security.internal_auth import (
    API_AUDIENCE,
    ISSUER,
    InternalAuthError,
    _b64,
    _signing_input,
    sign_user_token,
    verify_user_token,
)

VECTOR = (
    "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9."
    "eyJhdWQiOiJwYXBlcmxvb20tYXBpIiwiZW1haWwiOiJhZGFAZXhhbXBsZS5jb20iLCJleHAiOjE4OTM0NTYwMDAsImlhdCI6MTg5MzQ1NTcwMCwiaXNzIjoicGFwZXJsb29tLXdlYiIsInN1YiI6IjEwNDIifQ."
    "1tEBiaecs6fTAp9KqA318SfOW61RmB7FRgmUan1E2c4"
)


def test_padded_internal_auth_secret_matches_the_web_jwt_vector(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("INTERNAL_AUTH_SECRET", "test-secret\n")
    settings = Settings(_env_file=None)
    assert settings.internal_auth_secret == "test-secret"
    claims = verify_user_token(settings.internal_auth_secret, VECTOR, now=1893455700)
    assert claims.uid == "1042"
    assert claims.email == "ada@example.com"
    with pytest.raises(InternalAuthError):
        verify_user_token("test-secret\n", VECTOR, now=1893455700)


def test_sign_matches_the_web_jwt_vector() -> None:
    token = sign_user_token(
        "test-secret",
        "1042",
        "ada@example.com",
        ttl_seconds=300,
        now=1893455700,
    )
    assert token == VECTOR
    claims = verify_user_token("test-secret", token, now=1893455700)
    assert claims.uid == "1042"
    assert claims.email == "ada@example.com"


def test_verify_rejects_expiry_audience_and_secret() -> None:
    token = sign_user_token("test-secret", "1042", "ada@example.com", now=1_000)
    with pytest.raises(InternalAuthError):
        verify_user_token("test-secret", token, now=1_000 + 301)
    with pytest.raises(InternalAuthError):
        verify_user_token("other-secret", token, now=1_000)
    payload = {
        "aud": "paperloom-session",
        "email": "ada@example.com",
        "exp": 1300,
        "iat": 1000,
        "iss": ISSUER,
        "sub": "1042",
    }
    signing = _signing_input(payload)
    signature = hmac.new(b"test-secret", signing.encode("ascii"), hashlib.sha256).digest()
    session_token = f"{signing}.{_b64(signature)}"
    with pytest.raises(InternalAuthError):
        verify_user_token("test-secret", session_token, now=1000)
    assert API_AUDIENCE == "paperloom-api"


def test_verify_rejects_path_uids_and_future_iat() -> None:
    assert UID_PATTERN.fullmatch("alice/threads/t1") is None
    payload = {
        "aud": API_AUDIENCE,
        "email": "ada@example.com",
        "exp": 1300,
        "iat": 1000,
        "iss": ISSUER,
        "sub": "alice/threads/t1",
    }
    signing = _signing_input(payload)
    signature = hmac.new(b"test-secret", signing.encode("ascii"), hashlib.sha256).digest()
    forged = f"{signing}.{_b64(signature)}"
    with pytest.raises(InternalAuthError):
        verify_user_token("test-secret", forged, now=1000)

    future = sign_user_token("test-secret", "1042", "ada@example.com", now=10_000)
    with pytest.raises(InternalAuthError):
        verify_user_token("test-secret", future, now=10_000 - 3600)

    token = current_uid.set("alice/threads/t1")
    try:
        with pytest.raises(AuthRequired):
            require_uid()
    finally:
        current_uid.reset(token)


@pytest.mark.asyncio
async def test_hosted_routes_require_the_user_token(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    secret = "test-secret"
    settings = Settings(
        storage="gcp",
        data_dir=tmp_path,
        internal_auth_secret=secret,
        gcs_bucket="papers",
        kms_key="projects/sheiksadi-dev/locations/us-central1/keyRings/paperloom/cryptoKeys/byok-envelope",
    )

    async def fake_build(given: Settings):
        services = await build_services(Settings(storage="local", data_dir=tmp_path))
        services.settings = given
        return services

    monkeypatch.setattr("app.main.build_services", fake_build)
    app = create_app(settings)
    async with app.router.lifespan_context(app):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            health = await client.get("/health")
            assert health.status_code == 200
            assert health.json()["storage"] == "gcp"
            healthz = await client.get("/healthz")
            assert healthz.status_code == 200
            assert healthz.json()["ok"] is True

            denied = await client.get("/api/papers", headers={"Authorization": "Bearer browser-token"})
            assert denied.status_code == 401

            forged = await client.get(
                "/api/papers",
                headers={"X-PaperLoom-User-Token": "not-a-jwt"},
            )
            assert forged.status_code == 401

            token = sign_user_token(secret, "user-a", "a@example.com")
            allowed = await client.get(
                "/api/papers",
                headers={
                    "Authorization": "Bearer browser-token",
                    "X-PaperLoom-User-Token": token,
                },
            )
            assert allowed.status_code == 200
            assert allowed.json()["papers"] == []


@pytest.mark.asyncio
async def test_local_mode_does_not_require_a_user_token(tmp_path) -> None:
    app = create_app(Settings(storage="local", data_dir=tmp_path))
    async with app.router.lifespan_context(app):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            response = await client.get("/api/papers")
            assert response.status_code == 200
