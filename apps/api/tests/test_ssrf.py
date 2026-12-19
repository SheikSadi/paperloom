import logging
import socket

import httpx
import pytest

from app.security.redact import RedactFilter
from app.security.smoke import smoke_test_llm
from app.security.ssrf import SSRFError, validate_base_url


@pytest.mark.parametrize(
    "url",
    [
        "http://localhost/v1",
        "http://localhost:11434/v1",
        "http://127.0.0.1/v1",
        "http://127.0.0.1:8080/v1",
        "http://10.0.0.1/v1",
        "http://192.168.1.20/v1",
        "http://172.16.0.4/v1",
        "http://169.254.169.254/",
        "http://169.254.169.254/computeMetadata/v1/",
        "http://metadata.google.internal/computeMetadata/v1/",
        "file:///etc/passwd",
        "gopher://1.1.1.1/",
        "ftp://1.1.1.1/model",
        "http://user:secret@1.1.1.1/v1",
    ],
)
def test_ssrf_validator_rejects_blocked_targets(url: str) -> None:
    with pytest.raises(SSRFError):
        validate_base_url(url)


def test_local_storage_validator_allows_loopback_but_not_metadata() -> None:
    assert validate_base_url("http://127.0.0.1:11434/v1", allow_local=True)
    assert validate_base_url("http://[::1]:11434/v1", allow_local=True)
    with pytest.raises(SSRFError):
        validate_base_url("http://169.254.169.254/", allow_local=True)
    with pytest.raises(SSRFError):
        validate_base_url("http://127.0.0.1:11434/v1")
    with pytest.raises(SSRFError):
        validate_base_url("http://[::1]:11434/v1")


def test_ssrf_validator_allows_public_host(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_getaddrinfo(host, *_args, **_kwargs):
        assert host == "api.openai.com"
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("1.1.1.1", 0))]

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo)
    assert validate_base_url("https://api.openai.com/v1").startswith("https://api.openai.com/v1")


def test_ssrf_validator_rejects_host_that_resolves_private(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_getaddrinfo(_host, *_args, **_kwargs):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.1.2.3", 0))]

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo)
    with pytest.raises(SSRFError) as caught:
        validate_base_url("https://evil.example/v1")
    assert caught.value.reason == "blocked_ip"


@pytest.mark.asyncio
async def test_smoke_does_not_log_api_key(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    def fake_getaddrinfo(host, *_args, **_kwargs):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("1.1.1.1", 0))]

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo)
    secret = "sk-supersecretvalue1234"

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["authorization"] == f"Bearer {secret}"
        if request.url.path.endswith("/models"):
            return httpx.Response(404)
        return httpx.Response(200, json={"choices": [{"message": {"content": "p"}}]})

    caplog.set_level(logging.INFO)
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        result = await smoke_test_llm(
            "https://api.openai.com/v1",
            secret,
            "gpt-4o-mini",
            client=client,
        )
    assert result.ok is True
    assert result.method == "completion"
    assert secret not in caplog.text


@pytest.mark.asyncio
async def test_smoke_refuses_redirect_to_metadata(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_getaddrinfo(host, *_args, **_kwargs):
        if host == "example.com":
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 0))]
        raise AssertionError(f"unexpected DNS lookup for {host}")

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo)

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "example.com":
            return httpx.Response(302, headers={"location": "http://169.254.169.254/computeMetadata/v1/"})
        raise AssertionError(f"request escaped to {request.url}")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(SSRFError):
            await smoke_test_llm(
                "https://example.com/v1",
                "sk-supersecretvalue1234",
                "gpt-4o-mini",
                client=client,
            )


def test_empty_userinfo_is_rejected() -> None:
    with pytest.raises(SSRFError) as caught:
        validate_base_url("https://@1.1.1.1/v1")
    assert caught.value.reason == "credentials"


def test_redact_filter_scrubs_the_message_when_args_are_empty() -> None:
    secret = "sk-supersecretvalue1234"
    record = logging.LogRecord(
        name="app",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg=f"inline {secret}",
        args=(),
        exc_info=None,
    )
    assert RedactFilter().filter(record)
    assert secret not in record.getMessage()
    assert "[redacted]" in record.getMessage()


def test_child_logger_does_not_leak_secrets(caplog: pytest.LogCaptureFixture) -> None:
    from app.security.redact import install_redaction

    install_redaction()
    caplog.set_level(logging.INFO)
    secret = "sk-supersecretvalue1234"
    logging.getLogger("app.child").info("token %s", secret)
    logging.getLogger("app.child").info(f"plain {secret}")
    logging.getLogger("uvicorn.error").warning("header Bearer %s", secret)
    assert secret not in caplog.text
    assert "[redacted]" in caplog.text


def test_redact_filter_hides_keys() -> None:
    record = logging.LogRecord(
        name="app",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg="using %s",
        args=("sk-supersecretvalue1234",),
        exc_info=None,
    )
    assert RedactFilter().filter(record)
    rendered = record.getMessage()
    assert "sk-super" not in rendered
    assert "[redacted]" in rendered
