"""QA carryovers from the Milestone 1 review (N2, N4, N5)."""

import logging

import httpx
import pytest

from app.papers.headers import content_disposition
from app.security.http import SSRFNetworkBackend, ssrf_async_client
from app.security.redact import install_redaction


def test_bangla_filename_falls_back_to_paper_pdf() -> None:
    header = content_disposition("গবেষণা.pdf")
    assert 'filename="paper.pdf"' in header
    assert 'filename="pdf.pdf"' not in header
    assert "গবেষণা" not in header.split("filename*=")[0]
    assert "filename*=UTF-8''" in header
    assert "%E0%A6%97" in header


def test_exception_traceback_does_not_leak_secrets(caplog: pytest.LogCaptureFixture) -> None:
    install_redaction()
    secret = "sk-supersecretvalue1234"
    caplog.set_level(logging.ERROR)
    try:
        raise RuntimeError(f"provider rejected {secret} Bearer {secret}")
    except RuntimeError:
        logging.getLogger("app.child").exception("model call failed")
    assert secret not in caplog.text
    assert "sk-super" not in caplog.text
    assert "[redacted]" in caplog.text
    assert "Traceback" in caplog.text


@pytest.mark.asyncio
async def test_live_httpx_transport_has_ip_pinning_backend() -> None:
    """Fail if a future httpx stops honoring the pool network backend."""

    client = ssrf_async_client(timeout=httpx.Timeout(2.0, connect=1.0))
    try:
        transport = client._transport
        backend = transport._pool._network_backend
        assert isinstance(backend, SSRFNetworkBackend), type(backend).__name__
    finally:
        await client.aclose()
