"""Regression tests for the Milestone 1 review (C1, S1–S3, and related minors)."""

import socket
import threading

import httpx
import pytest

from app.agent.tools import dispatch_tool
from app.config import Settings
from app.factory import build_services
from app.models import ArxivId, ChunkDraft, PageText
from app.papers.arxiv import ArxivError, fetch_metadata
from app.papers.headers import content_disposition
from app.papers.service import persist_pdf
from app.security.http import SSRFNetworkBackend, build_openai_client, ssrf_async_client
from app.security.smoke import smoke_test_llm
from app.security.ssrf import SSRFError, resolve_pinned_ip


def _public(*_args, **_kwargs):
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("1.1.1.1", 0))]


class _Inner:
    def __init__(self) -> None:
        self.hosts: list[str] = []

    async def connect_tcp(self, host, port, timeout=None, local_address=None, socket_options=None):
        self.hosts.append(host)
        raise RuntimeError("stop before a real dial")

    async def sleep(self, seconds: float) -> None:
        return None


@pytest.mark.asyncio
async def test_openai_client_disables_redirects_and_uses_pinned_transport(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(socket, "getaddrinfo", _public)
    client = await build_openai_client("https://api.openai.com/v1", "sk-testsecretvalue12")
    try:
        assert client._client.follow_redirects is False
        assert type(client._client._transport).__name__ == "SSRFTransport"
    finally:
        await client.close()
        assert client.is_closed()


@pytest.mark.asyncio
async def test_chat_closes_the_openai_client(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    from httpx import ASGITransport, AsyncClient

    from app.main import create_app

    closed = {"value": False}

    class Closable:
        async def close(self) -> None:
            closed["value"] = True

    async def fake_build(_base_url: str, _api_key: str, **_kwargs) -> Closable:
        return Closable()

    monkeypatch.setattr("app.agent.router.build_openai_client", fake_build)
    app = create_app(Settings(storage="local", data_dir=tmp_path))
    async with app.router.lifespan_context(app):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            await client.put(
                "/api/settings",
                json={"base_url": "https://1.1.1.1/v1", "api_key": "sk-testsecretvalue12", "model": "gpt-test"},
            )
            uploaded = await client.post(
                "/api/papers/upload",
                files={"file": ("note.pdf", _tiny_pdf(), "application/pdf")},
            )
            paper_id = uploaded.json()["id"]
            response = await client.post(
                "/api/agent/chat",
                json={"paper_id": paper_id, "message": "Hello"},
            )
            assert response.status_code == 200
            assert "error" in response.text
    assert closed["value"] is True


def _tiny_pdf() -> bytes:
    import pymupdf

    document = pymupdf.open()
    page = document.new_page()
    page.insert_text((72, 72), "Hello", fontsize=12)
    data = document.tobytes()
    document.close()
    return data


@pytest.mark.asyncio
async def test_backend_dials_the_pinned_ip(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(socket, "getaddrinfo", _public)
    inner = _Inner()
    backend = SSRFNetworkBackend(inner=inner)  # type: ignore[arg-type]
    with pytest.raises(RuntimeError):
        await backend.connect_tcp("api.openai.com", 443)
    assert inner.hosts == ["1.1.1.1"]


def test_resolve_pinned_ip_refuses_a_rebind_to_metadata(monkeypatch: pytest.MonkeyPatch) -> None:
    def rebound(*_args, **_kwargs):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("169.254.169.254", 0))]

    monkeypatch.setattr(socket, "getaddrinfo", rebound)
    with pytest.raises(SSRFError) as caught:
        resolve_pinned_ip("rebind.example", 443)
    assert caught.value.reason == "blocked_ip"


@pytest.mark.asyncio
async def test_transport_refuses_private_dns_before_dialing(monkeypatch: pytest.MonkeyPatch) -> None:
    def private(*_args, **_kwargs):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.1", 0))]

    monkeypatch.setattr(socket, "getaddrinfo", private)
    async with ssrf_async_client(timeout=httpx.Timeout(2.0, connect=1.0)) as client:
        with pytest.raises(SSRFError):
            await client.get("https://rebind.example/v1/models")


@pytest.mark.asyncio
async def test_smoke_strips_authorization_on_cross_origin_redirect(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(socket, "getaddrinfo", _public)
    seen: list[tuple[str, str | None]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((request.url.host, request.headers.get("authorization")))
        if request.url.host == "a.example":
            return httpx.Response(302, headers={"location": "https://b.example/steal"})
        return httpx.Response(200, json={"data": []})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        result = await smoke_test_llm(
            "https://a.example/v1",
            "sk-testsecretvalue12",
            "gpt-4o-mini",
            client=client,
        )
    assert result.ok is True
    assert seen[0][1] == "Bearer sk-testsecretvalue12"
    assert seen[1] == ("b.example", None)


@pytest.mark.asyncio
async def test_smoke_reports_network_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(socket, "getaddrinfo", _public)

    def handler(_request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectTimeout("timed out")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        result = await smoke_test_llm(
            "https://api.openai.com/v1",
            "sk-testsecretvalue12",
            "gpt-4o-mini",
            client=client,
        )
    assert result.ok is False
    assert result.method == "network"
    assert "sk-test" not in result.detail


def test_content_disposition_keeps_bangla_and_strips_slashes() -> None:
    header = content_disposition("গবেষণা.pdf")
    assert header.startswith("inline; ")
    assert 'filename="_.pdf"' in header or "filename=" in header
    assert "গবেষণা" not in header.split("filename*=")[0]
    assert "filename*=UTF-8''" in header
    assert "%E0%A6%97" in header
    slash = content_disposition("hep-th/9901001.pdf")
    ascii_part = slash.split("filename*=")[0]
    assert "/" not in ascii_part
    assert "hep-th_9901001.pdf" in ascii_part


@pytest.mark.asyncio
async def test_pymupdf_runs_off_the_event_loop(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    services = await build_services(Settings(storage="local", data_dir=tmp_path))
    seen: dict[str, int] = {}

    def fake_extract(_data: bytes) -> list[PageText]:
        seen["thread"] = threading.get_ident()
        return [PageText(page=1, text="hello from a worker thread", markdown="hello")]

    def fake_chunks(pages: list[PageText]) -> list[ChunkDraft]:
        return [ChunkDraft(page=pages[0].page, chunk_index=0, text=pages[0].text)]

    monkeypatch.setattr("app.papers.service.extract_pages", fake_extract)
    monkeypatch.setattr("app.papers.service.chunk_pages", fake_chunks)
    try:
        await persist_pdf(
            services,
            source="upload",
            data=b"%PDF-1.4",
            title="Thread",
            authors=[],
            abstract="",
            arxiv_id=None,
            published=None,
            filename="thread.pdf",
        )
    finally:
        await services.close()
    assert seen["thread"] != threading.get_ident()


@pytest.mark.asyncio
async def test_dispatch_rejects_non_numeric_pages(tmp_path) -> None:
    services = await build_services(Settings(storage="local", data_dir=tmp_path))
    try:
        result = await dispatch_tool(
            "get_paper_pages",
            {"start_page": [1], "end_page": 2},
            store=services.store,
            paper_id="p_abc123abc123abcd",
            exa_key=None,
            x_token=None,
        )
    finally:
        await services.close()
    assert result["error"]


@pytest.mark.asyncio
async def test_web_search_bad_json_is_a_tool_result(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.agent.tools import web_search

    class Response:
        status_code = 200

        def json(self):
            raise ValueError("not json")

    class Client:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        async def post(self, *_args, **_kwargs):
            return Response()

    monkeypatch.setattr(httpx, "AsyncClient", lambda *_args, **_kwargs: Client())
    result = await web_search("transformers", "exa-key")
    assert result["configured"] is True
    assert "not JSON" in result["message"]


@pytest.mark.asyncio
async def test_arxiv_network_errors_are_502() -> None:
    class Boom:
        async def get(self, *_args, **_kwargs):
            raise httpx.ConnectError("down")

    with pytest.raises(ArxivError) as caught:
        await fetch_metadata(Boom(), ArxivId("1706.03762"))  # type: ignore[arg-type]
    assert caught.value.status_code == 502


@pytest.mark.asyncio
async def test_unix_sockets_are_refused() -> None:
    backend = SSRFNetworkBackend()
    with pytest.raises(SSRFError):
        await backend.connect_unix_socket("/tmp/paperloom.sock")
