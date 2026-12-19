"""SSRF-safe HTTP client shared by the smoke test and the chat model client.

Connections are made to the IP address that was just validated. TLS still uses
the original hostname for SNI. Redirects are not followed by the client.
"""

import asyncio

import httpcore
import httpx

from app.security.ssrf import SSRFError, resolve_pinned_ip, url_is_local_target, validate_base_url


class SSRFNetworkBackend(httpcore.AsyncNetworkBackend):
    """Dial the pinned public IP instead of asking the OS to resolve again."""

    def __init__(self, inner: httpcore.AsyncNetworkBackend | None = None) -> None:
        self._inner = inner or httpcore.AnyIOBackend()

    async def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,
        local_address: str | None = None,
        socket_options=None,
    ):
        pinned = await asyncio.to_thread(resolve_pinned_ip, host, port)
        return await self._inner.connect_tcp(
            pinned,
            port,
            timeout=timeout,
            local_address=local_address,
            socket_options=socket_options,
        )

    async def connect_unix_socket(self, path: str, timeout: float | None = None, socket_options=None):
        raise SSRFError("blocked_host")

    async def sleep(self, seconds: float) -> None:
        await self._inner.sleep(seconds)


class SSRFTransport(httpx.AsyncHTTPTransport):
    """httpx transport that re-checks the URL and pins DNS at connect time."""

    def __init__(self) -> None:
        super().__init__(retries=0, trust_env=False)
        self._pool._network_backend = SSRFNetworkBackend()

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        await asyncio.to_thread(validate_base_url, str(request.url))
        return await super().handle_async_request(request)


def ssrf_async_client(*, timeout: httpx.Timeout) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        transport=SSRFTransport(),
        follow_redirects=False,
        timeout=timeout,
        trust_env=False,
    )


async def build_openai_client(base_url: str, api_key: str, *, allow_local: bool = False):
    """OpenAI SDK client. Hosted BYOK stays on the SSRF-pinned transport.

    ``allow_local`` is only set for ``STORAGE=local``. Loopback and RFC1918
    URLs then use a plain client with redirects still disabled. Public URLs
    keep DNS pinning even on a local desk. Metadata addresses stay blocked.
    """

    from app.agent.openai_compat import OpenAICompatClient

    local_target = bool(allow_local) and url_is_local_target(base_url)
    safe = await asyncio.to_thread(validate_base_url, base_url, allow_local=allow_local)
    timeout = httpx.Timeout(60.0, connect=8.0)
    if local_target:
        http_client = httpx.AsyncClient(follow_redirects=False, timeout=timeout, trust_env=False)
    else:
        http_client = ssrf_async_client(timeout=timeout)
    try:
        from openai import AsyncOpenAI

        inner = AsyncOpenAI(api_key=api_key or "ollama", base_url=safe, http_client=http_client)
        return OpenAICompatClient(inner)
    except Exception:
        await http_client.aclose()
        raise
