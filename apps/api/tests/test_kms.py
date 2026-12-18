"""Cloud KMS envelope: real AES-256-GCM, mocked wrap and unwrap."""

import json
import logging
from contextlib import contextmanager

import pytest

from app.adapters.gcp import Envelope, KmsEnvelopeCipher, KmsKeyVault
from app.security.identity import current_email, current_uid
from tests.memory_firestore import MemoryFirestore

SECRET = "sk-supersecretvalue1234"


class FakeKms:
    def __init__(self) -> None:
        self.wrapped: list[bytes] = []

    async def wrap(self, dek: bytes) -> bytes:
        token = b"wrapped:" + dek
        self.wrapped.append(token)
        return token

    async def unwrap(self, wrapped: bytes) -> bytes:
        if not wrapped.startswith(b"wrapped:") or len(wrapped) != len(b"wrapped:") + 32:
            raise RuntimeError("unwrap failed")
        return wrapped[len(b"wrapped:") :]


@contextmanager
def as_user(uid: str, email: str = ""):
    uid_token = current_uid.set(uid)
    email_token = current_email.set(email)
    try:
        yield
    finally:
        current_uid.reset(uid_token)
        current_email.reset(email_token)


@pytest.mark.asyncio
async def test_envelope_round_trip_keeps_plaintext_out_of_storage(
    caplog: pytest.LogCaptureFixture,
) -> None:
    backend = MemoryFirestore()
    kms = FakeKms()
    cipher = KmsEnvelopeCipher(
        "projects/sheiksadi-dev/locations/us-central1/keyRings/paperloom/cryptoKeys/byok-envelope",
        kms=kms,
    )
    direct = await cipher.encrypt(b"plain-text", aad=b"user-a:llm.api_key")
    assert isinstance(direct, Envelope)
    assert direct.ciphertext != b"plain-text"
    assert await cipher.decrypt(direct, aad=b"user-a:llm.api_key") == b"plain-text"
    with pytest.raises(Exception):
        await cipher.decrypt(direct, aad=b"user-b:llm.api_key")

    vault = KmsKeyVault(backend, cipher)
    caplog.set_level(logging.DEBUG)
    with as_user("user-a", "a@example.com"):
        await vault.put("llm.api_key", SECRET)
        await vault.put("exa.api_key", "exa-live-key-value")
        assert await vault.get("llm.api_key") == SECRET
        assert await vault.get("exa.api_key") == "exa-live-key-value"
        await vault.put("llm.api_key", "")
        assert await vault.get("llm.api_key") is None
        assert await vault.get("exa.api_key") == "exa-live-key-value"

    stored = backend.docs["users/user-a"]
    serialized = json.dumps(stored)
    assert SECRET not in serialized
    assert "sk-super" not in serialized
    assert "exa-live-key-value" not in serialized
    assert stored["key_last4"] is None
    assert stored["secrets"]["llm.api_key"] == {"cleared": True}
    assert stored["secrets"]["exa.api_key"]["key_last4"] == "alue"
    assert stored["plan"] == "free"
    assert stored["credit_balance_microusd"] == 0
    assert SECRET not in caplog.text

    stolen = json.loads(serialized)
    backend.docs["users/user-b"] = stolen
    with as_user("user-b"):
        assert await vault.get("exa.api_key") is None
    assert SECRET not in caplog.text
    assert kms.wrapped


@pytest.mark.asyncio
async def test_preferences_skip_kms_and_unwrap_uses_the_envelope_key() -> None:
    backend = MemoryFirestore()
    kms = FakeKms()
    cipher = KmsEnvelopeCipher("projects/sheiksadi-dev/locations/us-central1/keyRings/paperloom/cryptoKeys/byok-envelope", kms=kms)
    vault = KmsKeyVault(backend, cipher)
    before = len(kms.wrapped)
    with as_user("user-a"):
        await vault.put("llm.provider", "gemini")
        await vault.put("llm.model", "gemini-2.5-flash")
        await vault.put("llm.base_url", "https://example.invalid/v1")
        assert await vault.get("llm.provider") == "gemini"
        assert await vault.get("llm.model") == "gemini-2.5-flash"
    assert len(kms.wrapped) == before
    assert backend.docs["users/user-a"]["prefs"]["llm.model"] == "gemini-2.5-flash"
    assert "secrets" not in backend.docs["users/user-a"] or "llm.model" not in (backend.docs["users/user-a"].get("secrets") or {})

    seen: dict[str, str | None] = {}

    def unwrap(_wrapped: bytes, kek_resource: str | None = None) -> bytes:
        seen["kek"] = kek_resource
        raise RuntimeError("stop")

    plain_cipher = KmsEnvelopeCipher("projects/default/keys/byok")
    plain_cipher._unwrap_sync = unwrap  # type: ignore[method-assign]
    envelope = Envelope(
        ciphertext=b"cipher",
        encrypted_dek=b"dek",
        nonce=b"nonce-12-bytes",
        kek_resource="projects/other/keys/rotated",
    )
    with pytest.raises(RuntimeError):
        await plain_cipher.decrypt(envelope, aad=b"user-a:llm.api_key")
    assert seen["kek"] == "projects/other/keys/rotated"


@pytest.mark.asyncio
async def test_replace_me_is_not_a_platform_key(monkeypatch: pytest.MonkeyPatch) -> None:
    backend = MemoryFirestore()
    cipher = KmsEnvelopeCipher(
        "projects/sheiksadi-dev/locations/us-central1/keyRings/paperloom/cryptoKeys/byok-envelope",
        kms=FakeKms(),
    )
    vault = KmsKeyVault(backend, cipher)
    monkeypatch.setenv("EXA_API_KEY", "replace-me")
    monkeypatch.setenv("X_BEARER_TOKEN", "  Replace-Me  ")
    with as_user("user-a"):
        assert await vault.get("exa.api_key") is None
        assert await vault.get("x.bearer_token") is None
        assert await vault.secret_origin("exa.api_key") == "none"
        assert await vault.secret_origin("x.bearer_token") == "none"

    monkeypatch.setenv("EXA_API_KEY", "exa-live-key")
    with as_user("user-a"):
        assert await vault.get("exa.api_key") == "exa-live-key"
        assert await vault.secret_origin("exa.api_key") == "platform"
        assert await vault.secret_origin("x.bearer_token") == "none"
