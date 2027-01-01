"""Official OpenAI SDK path for Ollama and other OpenAI-schema servers."""

from types import SimpleNamespace

import pytest

from app.agent.openai_compat import (
    LOCAL_PLACEHOLDER_KEY,
    OpenAICompatClient,
    placeholder_api_key,
    tools_unsupported,
)
from app.security.http import build_openai_client
from app.security.ssrf import SSRFError, validate_base_url


def test_local_blank_key_uses_ollama_placeholder() -> None:
    assert placeholder_api_key("", storage="local", base_url="http://127.0.0.1:11434/v1") == LOCAL_PLACEHOLDER_KEY
    assert placeholder_api_key(None, storage="local", base_url="http://localhost:11434/v1") == "ollama"
    assert placeholder_api_key("sk-live", storage="local") == "sk-live"
    assert placeholder_api_key("", storage="gcp", base_url="http://127.0.0.1:11434/v1") is None
    assert placeholder_api_key("", storage="local", base_url="https://api.openai.com/v1") is None


def test_local_mode_allows_ollama_loopback_and_docker_host(monkeypatch: pytest.MonkeyPatch) -> None:
    import socket

    def fake_getaddrinfo(host, port, *_args, **_kwargs):
        if host == "localhost":
            return [
                (socket.AF_INET6, socket.SOCK_STREAM, 6, "", ("::1", port, 0, 0)),
                (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", port)),
            ]
        if host == "host.docker.internal":
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("172.17.0.1", port))]
        raise socket.gaierror("unexpected host")

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo)
    assert validate_base_url("http://localhost:11434/v1", allow_local=True).startswith("http://localhost:11434/v1")
    assert validate_base_url("http://127.0.0.1:11434/v1", allow_local=True).startswith("http://127.0.0.1:11434/v1")
    assert validate_base_url("http://[::1]:11434/v1", allow_local=True).startswith("http://[::1]:11434/v1")
    assert "host.docker.internal" in validate_base_url(
        "http://host.docker.internal:11434/v1",
        allow_local=True,
    )


def test_hosted_byok_rejects_ipv6_loopback_and_dual_stack_localhost(monkeypatch: pytest.MonkeyPatch) -> None:
    import socket

    def fake_getaddrinfo(host, port, *_args, **_kwargs):
        if host == "localhost":
            return [
                (socket.AF_INET6, socket.SOCK_STREAM, 6, "", ("::1", port, 0, 0)),
                (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", port)),
            ]
        raise socket.gaierror("unexpected host")

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo)
    with pytest.raises(SSRFError):
        validate_base_url("http://localhost:11434/v1")
    with pytest.raises(SSRFError):
        validate_base_url("http://[::1]:11434/v1")


def test_hosted_byok_still_rejects_local_and_metadata_urls() -> None:
    for url in (
        "http://localhost:11434/v1",
        "http://127.0.0.1:11434/v1",
        "http://host.docker.internal:11434/v1",
        "http://192.168.1.20/v1",
        "http://169.254.169.254/",
        "http://metadata.google.internal/",
    ):
        with pytest.raises(SSRFError):
            validate_base_url(url)


def test_local_mode_still_blocks_metadata() -> None:
    with pytest.raises(SSRFError):
        validate_base_url("http://169.254.169.254/", allow_local=True)
    with pytest.raises(SSRFError):
        validate_base_url("http://metadata.google.internal/", allow_local=True)


def test_tools_unsupported_detects_local_server_errors() -> None:
    assert tools_unsupported(RuntimeError("registry.ollama.ai/library/llama does not support tools"))
    assert tools_unsupported(RuntimeError("unknown field tools"))
    assert tools_unsupported(RuntimeError("rate limited")) is False


class _Stream:
    def __init__(self, chunks: list) -> None:
        self._chunks = list(chunks)

    def __aiter__(self):
        return self

    async def __anext__(self):
        if not self._chunks:
            raise StopAsyncIteration
        return self._chunks.pop(0)


class _InnerCompletions:
    def __init__(self, *, fail_tools: bool = False) -> None:
        self.fail_tools = fail_tools
        self.calls: list[dict] = []

    async def create(self, **kwargs):
        self.calls.append(kwargs)
        if self.fail_tools and kwargs.get("tools"):
            raise RuntimeError("this model does not support tools")
        chunk = SimpleNamespace(
            choices=[SimpleNamespace(delta=SimpleNamespace(content="pong", tool_calls=None), finish_reason=None)],
            usage=SimpleNamespace(prompt_tokens=3, completion_tokens=1),
        )
        if kwargs.get("stream"):
            return _Stream([chunk])
        return chunk


class _InnerClient:
    def __init__(self, completions: _InnerCompletions) -> None:
        self.chat = SimpleNamespace(completions=completions)
        self._client = SimpleNamespace(follow_redirects=False)
        self._closed = False

    def is_closed(self) -> bool:
        return self._closed

    async def close(self) -> None:
        self._closed = True


@pytest.mark.asyncio
async def test_openai_sdk_wrapper_streams_and_retries_without_tools() -> None:
    inner = _InnerClient(_InnerCompletions(fail_tools=True))
    client = OpenAICompatClient(inner)
    stream = await client.chat.completions.create(
        model="llama3.2",
        messages=[{"role": "user", "content": "ping"}],
        tools=[{"type": "function", "function": {"name": "search_paper"}}],
        stream=True,
    )
    texts = []
    async for chunk in stream:
        texts.append(chunk.choices[0].delta.content)
    assert texts == ["pong"]
    assert inner.chat.completions.calls[0]["tools"]
    assert "tools" not in inner.chat.completions.calls[1]
    await client.close()
    assert client.is_closed()


@pytest.mark.asyncio
async def test_openai_final_step_keeps_tools_and_sets_tool_choice_none() -> None:
    inner = _InnerClient(_InnerCompletions(fail_tools=False))
    client = OpenAICompatClient(inner)
    tools = [{"type": "function", "function": {"name": "search_paper"}}]
    stream = await client.chat.completions.create(
        model="gpt-4o-mini",
        messages=[{"role": "user", "content": "Answer now."}],
        tools=tools,
        tool_choice="none",
        stream=True,
    )
    async for _chunk in stream:
        pass
    sent = inner.chat.completions.calls[0]
    assert sent["tools"] == tools
    assert sent["tool_choice"] == "none"
    await client.close()


@pytest.mark.asyncio
async def test_openai_sdk_wrapper_keeps_tool_calls_when_supported() -> None:
    inner = _InnerClient(_InnerCompletions(fail_tools=False))
    client = OpenAICompatClient(inner)
    stream = await client.chat.completions.create(
        model="gpt-4o-mini",
        messages=[{"role": "user", "content": "ping"}],
        tools=[{"type": "function", "function": {"name": "search_paper"}}],
        stream=True,
    )
    chunks = [chunk async for chunk in stream]
    assert chunks[0].usage.prompt_tokens == 3
    assert inner.chat.completions.calls[0]["stream"] is True
    assert inner.chat.completions.calls[0]["tools"]


@pytest.mark.asyncio
async def test_build_openai_client_uses_sdk_and_allows_local_ollama() -> None:
    client = await build_openai_client("http://127.0.0.1:11434/v1", "ollama", allow_local=True)
    try:
        assert client._client.follow_redirects is False
        assert type(client._client._transport).__name__ != "SSRFTransport"
    finally:
        await client.close()


@pytest.mark.asyncio
async def test_build_openai_client_still_pins_public_hosts(monkeypatch: pytest.MonkeyPatch) -> None:
    import socket

    def fake_getaddrinfo(host, *_args, **_kwargs):
        assert host == "api.openai.com"
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("1.1.1.1", 0))]

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo)
    client = await build_openai_client("https://api.openai.com/v1", "sk-testsecretvalue12")
    try:
        assert type(client._client._transport).__name__ == "SSRFTransport"
    finally:
        await client.close()


@pytest.mark.asyncio
async def test_hosted_client_refuses_ollama_loopback() -> None:
    with pytest.raises(SSRFError):
        await build_openai_client("http://127.0.0.1:11434/v1", "ollama", allow_local=False)
