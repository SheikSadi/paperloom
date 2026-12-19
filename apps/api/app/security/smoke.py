"""Live BYOK check. Logs the host and status only — never the API key."""

import logging
from dataclasses import dataclass
from urllib.parse import urljoin, urlparse

import httpx

from app.agent.providers import GeminiManagedProvider
from app.security.http import ssrf_async_client
from app.security.ssrf import SSRFError, assert_safe_base_url

logger = logging.getLogger(__name__)

_REDIRECTS = {301, 302, 303, 307, 308}


@dataclass(slots=True)
class SmokeResult:
    ok: bool
    method: str
    detail: str
    input_tokens: int = 0
    output_tokens: int = 0


async def smoke_test_llm(
    base_url: str,
    api_key: str,
    model: str,
    *,
    provider: str = "openai",
    client: httpx.AsyncClient | None = None,
    allow_local: bool = False,
) -> SmokeResult:
    if provider.strip().lower() == "gemini":
        return SmokeResult(
            ok=False,
            method="gemini",
            detail=GeminiManagedProvider().refuse_message(),
        )
    from app.agent.openai_compat import placeholder_api_key

    resolved_key = placeholder_api_key(
        api_key,
        storage="local" if allow_local else "gcp",
        base_url=base_url,
    )
    if not resolved_key:
        return SmokeResult(ok=False, method="config", detail="An API key is required.")

    safe = await assert_safe_base_url(base_url, allow_local=allow_local)
    root = safe.rstrip("/") + "/"
    hostname = urlparse(safe).hostname or ""
    owns_client = client is None
    if client is not None:
        http = client
    elif allow_local:
        from app.security.ssrf import url_is_local_target

        if url_is_local_target(safe):
            http = httpx.AsyncClient(
                timeout=httpx.Timeout(20.0, connect=8.0),
                follow_redirects=False,
                trust_env=False,
            )
        else:
            http = ssrf_async_client(timeout=httpx.Timeout(20.0, connect=8.0))
    else:
        http = ssrf_async_client(timeout=httpx.Timeout(20.0, connect=8.0))
    headers = {"Authorization": f"Bearer {resolved_key}"}
    try:
        models = await _request_checked(
            http, "GET", urljoin(root, "models"), headers=headers, allow_local=allow_local
        )
        logger.info("llm smoke test host=%s method=models status=%s", hostname, models.status_code)
        if models.status_code == 200:
            return SmokeResult(ok=True, method="models", detail="GET /models succeeded.")

        payload = {
            "model": model or "gpt-4o-mini",
            "messages": [{"role": "user", "content": "ping"}],
            "max_tokens": 1,
            "temperature": 0,
        }
        completion = await _request_checked(
            http,
            "POST",
            urljoin(root, "chat/completions"),
            headers={**headers, "Content-Type": "application/json"},
            json=payload,
            allow_local=allow_local,
        )
        logger.info(
            "llm smoke test host=%s method=completion status=%s",
            hostname,
            completion.status_code,
        )
        if completion.status_code < 300:
            return SmokeResult(
                ok=True,
                method="completion",
                detail="A one-token completion succeeded.",
            )
        return SmokeResult(
            ok=False,
            method="completion",
            detail=f"The provider returned HTTP {completion.status_code}.",
        )
    except httpx.HTTPError:
        logger.info("llm smoke test host=%s method=network status=unreachable", hostname)
        return SmokeResult(ok=False, method="network", detail="Could not connect to the provider.")
    finally:
        if owns_client:
            await http.aclose()


def _origin(url: str) -> tuple[str, str | None, int | None]:
    parsed = urlparse(url)
    return (parsed.scheme.lower(), (parsed.hostname or "").lower(), parsed.port)


def _without_authorization(headers: dict[str, str]) -> dict[str, str]:
    return {key: value for key, value in headers.items() if key.lower() != "authorization"}


async def _request_checked(
    client: httpx.AsyncClient,
    method: str,
    url: str,
    allow_local: bool = False,
    **kwargs: object,
) -> httpx.Response:
    """Follow at most a few redirects. Drop the API key when the origin changes."""

    current = url
    original = _origin(url)
    headers = dict(kwargs.pop("headers") or {})  # type: ignore[arg-type]
    for _ in range(3):
        await assert_safe_base_url(current, allow_local=allow_local)
        hop_headers = headers if _origin(current) == original else _without_authorization(headers)
        response = await client.request(
            method,
            current,
            follow_redirects=False,
            headers=hop_headers,
            **kwargs,
        )
        if response.status_code not in _REDIRECTS:
            return response
        location = response.headers.get("location")
        if not location:
            return response
        current = urljoin(current, location)
    raise SSRFError("blocked_host")
