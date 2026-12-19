"""Managed Gemini for the hosted desk.

``gemini-3.8-flash`` is the default. ``gemini-4-hydrogen`` is the other selectable
model. The client is Vertex AI via ``google-genai``, constructed only when a
hosted turn asks for Gemini. Token counts come from ``usage_metadata`` and are
returned unchanged so the chat route can write them to ``usage_events``.

Vertex is called at ``VERTEX_LOCATION`` (default ``global``). Cloud Run, KMS,
GCS, and Firestore keep ``GCP_REGION``.

Bring-your-own OpenAI-compatible endpoints stay on the SSRF-pinned client in
``app.security.http`` and do not go through this module.
"""

import json
from dataclasses import dataclass
from types import SimpleNamespace
from typing import Any

DEFAULT_MODEL = "gemini-3.8-flash"
PRO_MODEL = "gemini-4-hydrogen"
ALLOWED_MODELS = (DEFAULT_MODEL, PRO_MODEL)
LEGACY_MODELS = {
    "gemini-2.5-flash": DEFAULT_MODEL,
    "gemini-3-flash-preview": DEFAULT_MODEL,
    "gemini-2.5-pro": PRO_MODEL,
    "gemini-3.1-pro-preview": PRO_MODEL,
}


@dataclass(frozen=True, slots=True)
class TokenUsage:
    input_tokens: int = 0
    output_tokens: int = 0


@dataclass(slots=True)
class GeminiResult:
    text: str
    tool_calls: list[dict[str, Any]]
    usage: TokenUsage


def resolve_gemini_model(model: str | None) -> str:
    candidate = (model or "").strip()
    if candidate in ALLOWED_MODELS:
        return candidate
    mapped = LEGACY_MODELS.get(candidate)
    if mapped:
        return mapped
    return DEFAULT_MODEL


def vertex_location_of(settings: Any) -> str:
    location = str(getattr(settings, "vertex_location", "") or "").strip()
    return location or "global"


def _function_declarations(tools: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    declarations = []
    for tool in tools or []:
        function = tool.get("function") or {}
        name = function.get("name")
        if not name:
            continue
        declarations.append(
            {
                "name": name,
                "description": function.get("description") or "",
                "parameters": function.get("parameters") or {"type": "object", "properties": {}},
            }
        )
    return declarations


def _contents(messages: list[dict[str, Any]]) -> tuple[str, list[dict[str, Any]]]:
    system_parts: list[str] = []
    contents: list[dict[str, Any]] = []
    names_by_id: dict[str, str] = {}
    for message in messages:
        role = message.get("role")
        if role == "system":
            if message.get("content"):
                system_parts.append(str(message["content"]))
            continue
        if role == "user":
            contents.append({"role": "user", "parts": [{"text": str(message.get("content") or "")}]})
            continue
        if role == "assistant":
            parts: list[dict[str, Any]] = []
            if message.get("content"):
                parts.append({"text": str(message["content"])})
            for call in message.get("tool_calls") or []:
                function = call.get("function") or {}
                name = str(function.get("name") or "")
                raw_args = function.get("arguments") or "{}"
                try:
                    args = json.loads(raw_args) if isinstance(raw_args, str) else dict(raw_args)
                except (json.JSONDecodeError, TypeError, ValueError):
                    args = {}
                if not isinstance(args, dict):
                    args = {"value": args}
                call_id = str(call.get("id") or "")
                if call_id:
                    names_by_id[call_id] = name
                parts.append({"function_call": {"name": name, "args": args}})
            if parts:
                contents.append({"role": "model", "parts": parts})
            continue
        if role == "tool":
            raw = message.get("content") or "{}"
            try:
                payload = json.loads(raw) if isinstance(raw, str) else raw
            except json.JSONDecodeError:
                payload = {"result": raw}
            if not isinstance(payload, dict):
                payload = {"result": payload}
            name = names_by_id.get(str(message.get("tool_call_id") or ""), "") or "tool"
            contents.append(
                {
                    "role": "user",
                    "parts": [{"function_response": {"name": name, "response": payload}}],
                }
            )
    return "\n\n".join(system_parts), contents


def _usage_of(response: Any) -> TokenUsage:
    meta = getattr(response, "usage_metadata", None)
    prompt = getattr(meta, "prompt_token_count", None) if meta is not None else None
    output = getattr(meta, "candidates_token_count", None) if meta is not None else None
    if isinstance(meta, dict):
        prompt = meta.get("prompt_token_count", prompt)
        output = meta.get("candidates_token_count", output)
    return TokenUsage(input_tokens=int(prompt or 0), output_tokens=int(output or 0))


def _text_of(response: Any) -> str:
    try:
        text = response.text
    except Exception:
        return ""
    return text if isinstance(text, str) else ""


def _calls_of(response: Any) -> list[dict[str, Any]]:
    calls = getattr(response, "function_calls", None) or []
    parsed: list[dict[str, Any]] = []
    for call in calls:
        if isinstance(call, dict):
            name = str(call.get("name") or "")
            args = call.get("args") or {}
        else:
            name = str(getattr(call, "name", "") or "")
            args = getattr(call, "args", None) or {}
        if not isinstance(args, dict):
            try:
                args = dict(args)
            except (TypeError, ValueError):
                args = {}
        parsed.append({"name": name, "args": args})
    return parsed


class ManagedGeminiProvider:
    """Vertex Gemini client. ``client`` is injectable so tests never import the SDK."""

    name = "gemini"

    def __init__(
        self,
        *,
        project: str,
        location: str,
        model: str | None,
        client: Any | None = None,
        max_output_tokens: int = 4096,
    ) -> None:
        self.project = project
        self.location = location
        self.model = resolve_gemini_model(model)
        self.max_output_tokens = max(1, int(max_output_tokens))
        self._client = client

    def _sdk(self) -> Any:
        if self._client is not None:
            return self._client
        from google import genai

        self._client = genai.Client(
            vertexai=True,
            project=self.project,
            location=self.location,
        )
        return self._client

    async def generate(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
    ) -> GeminiResult:
        system, contents = _contents(messages)
        if not contents:
            contents = [{"role": "user", "parts": [{"text": ""}]}]
        config: dict[str, Any] = {
            "temperature": 0.2,
            "max_output_tokens": self.max_output_tokens,
        }
        if system:
            config["system_instruction"] = system
        declarations = _function_declarations(tools)
        if declarations:
            config["tools"] = [{"function_declarations": declarations}]
        response = await self._sdk().aio.models.generate_content(
            model=self.model,
            contents=contents,
            config=config,
        )
        return GeminiResult(text=_text_of(response), tool_calls=_calls_of(response), usage=_usage_of(response))


def _chunk(*, content: str | None = None, tool_calls: list[Any] | None = None, usage: Any | None = None) -> Any:
    delta = SimpleNamespace(content=content, tool_calls=tool_calls)
    choices = []
    if content is not None or tool_calls:
        choices.append(SimpleNamespace(delta=delta, finish_reason=None))
    return SimpleNamespace(choices=choices, usage=usage)


def _tool(index: int, call_id: str, name: str, arguments: str) -> Any:
    function = SimpleNamespace(name=name, arguments=arguments)
    return SimpleNamespace(index=index, id=call_id, function=function)


class _Completions:
    def __init__(self, provider: ManagedGeminiProvider) -> None:
        self._provider = provider

    async def create(self, **kwargs: Any) -> Any:
        result = await self._provider.generate(kwargs.get("messages") or [], kwargs.get("tools"))
        chunks: list[Any] = []
        if result.text:
            chunks.append(_chunk(content=result.text))
        for index, call in enumerate(result.tool_calls):
            chunks.append(
                _chunk(
                    tool_calls=[
                        _tool(
                            index,
                            f"call_{index}",
                            call["name"],
                            json.dumps(call["args"]),
                        )
                    ]
                )
            )
        chunks.append(
            _chunk(
                usage=SimpleNamespace(
                    prompt_tokens=result.usage.input_tokens,
                    completion_tokens=result.usage.output_tokens,
                )
            )
        )

        async def iterate():
            for chunk in chunks:
                yield chunk

        return iterate()


class ManagedGeminiClient:
    """OpenAI-shaped shim so the existing ReAct loop can stream Gemini turns."""

    def __init__(self, provider: ManagedGeminiProvider) -> None:
        self.provider = provider
        self.model = provider.model
        self.chat = SimpleNamespace(completions=_Completions(provider))

    async def close(self) -> None:
        client = self.provider._client
        if client is None:
            return
        closer = getattr(client, "aclose", None) or getattr(client, "close", None)
        if closer is None:
            return
        result = closer()
        if hasattr(result, "__await__"):
            await result


def managed_gemini_client(settings: Any, model: str | None) -> ManagedGeminiClient:
    provider = ManagedGeminiProvider(
        project=settings.gcp_project,
        location=vertex_location_of(settings),
        model=model or settings.gemini_model,
        max_output_tokens=getattr(settings, "gemini_max_output_tokens", 4096),
    )
    return ManagedGeminiClient(provider)


async def _close_provider_client(provider: ManagedGeminiProvider) -> None:
    client = provider._client
    if client is None:
        return
    closer = getattr(client, "aclose", None) or getattr(client, "close", None)
    if closer is None:
        return
    result = closer()
    if hasattr(result, "__await__"):
        await result


async def smoke_managed_gemini(settings: Any, model: str | None):
    """One short completion. The reply text is not returned or logged."""

    from app.security.smoke import SmokeResult

    provider = ManagedGeminiProvider(
        project=settings.gcp_project,
        location=vertex_location_of(settings),
        model=model or settings.gemini_model,
        max_output_tokens=16,
    )
    try:
        try:
            result = await provider.generate(
                [{"role": "user", "content": "Reply with the single letter p."}],
                tools=None,
            )
        except Exception:
            return SmokeResult(ok=False, method="gemini", detail="Gemini could not be reached.")
        if not result.text.strip():
            return SmokeResult(ok=False, method="gemini", detail="Gemini returned an empty reply.")
        return SmokeResult(
            ok=True,
            method="gemini",
            detail=f"Gemini replied ({result.usage.input_tokens} in / {result.usage.output_tokens} out).",
            input_tokens=result.usage.input_tokens,
            output_tokens=result.usage.output_tokens,
        )
    finally:
        await _close_provider_client(provider)
