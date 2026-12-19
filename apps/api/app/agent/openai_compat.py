"""Official OpenAI SDK client for OpenAI-schema models, including Ollama.

Streaming and tool calling go through ``AsyncOpenAI``. When a local server
rejects the ``tools`` field, the same turn is retried without tools so a
plain chat model can still answer. Hosted BYOK keeps the SSRF-pinned HTTP
transport; only ``STORAGE=local`` may dial loopback or RFC1918.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

LOCAL_PLACEHOLDER_KEY = "ollama"

_TOOL_MARKERS = (
    "does not support tool",
    "tools are not supported",
    "tool calling is not supported",
    "unknown field tools",
    "unexpected field tools",
    "unrecognized request argument: tools",
    "extra inputs are not permitted",
    "tools is not supported",
    "function calling is not supported",
    "does not support functions",
    "invalid tools",
)


def placeholder_api_key(api_key: str | None, *, storage: str, base_url: str | None = None) -> str | None:
    """Local servers often ignore auth. Hosted BYOK still requires a real key."""

    value = (api_key or "").strip()
    if value:
        return value
    if (storage or "").strip().lower() != "local":
        return None
    if base_url:
        from app.security.ssrf import url_is_local_target

        if url_is_local_target(base_url):
            return LOCAL_PLACEHOLDER_KEY
        return None
    return LOCAL_PLACEHOLDER_KEY


def tools_unsupported(exc: BaseException) -> bool:
    text = str(getattr(exc, "message", None) or exc).lower()
    body = getattr(exc, "body", None)
    if isinstance(body, dict):
        text = f"{text} {body}".lower()
    elif isinstance(body, str):
        text = f"{text} {body}".lower()
    return any(marker in text for marker in _TOOL_MARKERS)


def _without_tools(kwargs: dict[str, Any]) -> dict[str, Any]:
    cleaned = dict(kwargs)
    cleaned.pop("tools", None)
    cleaned.pop("tool_choice", None)
    cleaned.pop("parallel_tool_calls", None)
    return cleaned


class _FallbackStream:
    def __init__(self, owner: "_FallbackCompletions", kwargs: dict[str, Any], stream: Any) -> None:
        self._owner = owner
        self._kwargs = kwargs
        self._stream = stream
        self._started = False
        self._retried = False

    def __aiter__(self) -> "_FallbackStream":
        return self

    async def __anext__(self) -> Any:
        try:
            item = await self._stream.__anext__()
            self._started = True
            return item
        except StopAsyncIteration:
            raise
        except Exception as exc:
            if self._started or self._retried or not self._kwargs.get("tools") or not tools_unsupported(exc):
                raise
            self._retried = True
            self._stream = await self._owner._create_raw(_without_tools(self._kwargs))
            item = await self._stream.__anext__()
            self._started = True
            return item


class _FallbackCompletions:
    def __init__(self, inner: Any) -> None:
        self._inner = inner

    async def _create_raw(self, kwargs: dict[str, Any]) -> Any:
        return await self._inner.create(**kwargs)

    async def create(self, **kwargs: Any) -> Any:
        try:
            result = await self._create_raw(kwargs)
        except Exception as exc:
            if kwargs.get("tools") and tools_unsupported(exc):
                result = await self._create_raw(_without_tools(kwargs))
            else:
                raise
        if kwargs.get("stream"):
            return _FallbackStream(self, kwargs, result)
        return result


class OpenAICompatClient:
    """Thin wrapper so the ReAct loop can keep calling ``chat.completions.create``."""

    def __init__(self, inner: Any) -> None:
        self._inner = inner
        self._client = getattr(inner, "_client", None)
        self.chat = SimpleNamespace(completions=_FallbackCompletions(inner.chat.completions))

    def is_closed(self) -> bool:
        checker = getattr(self._inner, "is_closed", None)
        if callable(checker):
            return bool(checker())
        client = self._client
        return bool(getattr(client, "is_closed", False))

    async def close(self) -> None:
        closer = getattr(self._inner, "close", None) or getattr(self._inner, "aclose", None)
        if closer is None:
            return
        result = closer()
        if hasattr(result, "__await__"):
            await result
