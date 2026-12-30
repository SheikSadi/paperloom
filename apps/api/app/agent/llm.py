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
import logging
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any

from app.security.redact import scrub

logger = logging.getLogger(__name__)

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
class ToolCall:
    """One model-emitted function call, including Gemini thought signatures."""

    name: str
    args: dict[str, Any]
    id: str = ""
    thought_signature: bytes | str | None = None


@dataclass(slots=True)
class GeminiResult:
    text: str
    tool_calls: list[dict[str, Any]]
    usage: TokenUsage
    thought_parts: list[dict[str, Any]] = field(default_factory=list)
    finish_reason: str = ""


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


def _signature_of(obj: Any) -> bytes | str | None:
    if obj is None:
        return None
    if isinstance(obj, dict):
        value = obj.get("thought_signature", obj.get("thoughtSignature"))
    else:
        value = getattr(obj, "thought_signature", None)
        if value is None:
            value = getattr(obj, "thoughtSignature", None)
    if value is None or value == "":
        return None
    if isinstance(value, (bytes, str)):
        return value
    try:
        return bytes(value)
    except (TypeError, ValueError):
        return None


def _attr(obj: Any, *names: str) -> Any:
    if obj is None:
        return None
    if isinstance(obj, dict):
        for name in names:
            if name in obj and obj[name] is not None:
                return obj[name]
        return None
    for name in names:
        value = getattr(obj, name, None)
        if value is not None:
            return value
    return None


def _candidate_parts(response: Any) -> list[Any]:
    candidates = _attr(response, "candidates") or []
    if not candidates:
        return []
    content = _attr(candidates[0], "content")
    parts = _attr(content, "parts") or []
    return list(parts)


def _is_thought_part(part: Any) -> bool:
    thought = _attr(part, "thought")
    return bool(thought) and _attr(part, "function_call", "functionCall") is None


def _thought_part_dict(part: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {"thought": True}
    text = _attr(part, "text")
    if text:
        payload["text"] = str(text)
    signature = _signature_of(part)
    if signature is not None:
        payload["thought_signature"] = signature
    return payload


def _function_call_of(part: Any) -> Any:
    return _attr(part, "function_call", "functionCall")


def _parse_args(raw_args: Any) -> dict[str, Any]:
    try:
        args = json.loads(raw_args) if isinstance(raw_args, str) else dict(raw_args or {})
    except (json.JSONDecodeError, TypeError, ValueError):
        args = {}
    if not isinstance(args, dict):
        return {"value": args}
    return args


def _call_dict(call: Any, *, thought_signature: bytes | str | None = None) -> dict[str, Any] | None:
    if isinstance(call, dict):
        name = str(call.get("name") or "")
        args = call.get("args") or {}
        call_id = str(call.get("id") or "")
        signature = thought_signature if thought_signature is not None else _signature_of(call)
    else:
        name = str(getattr(call, "name", "") or "")
        args = getattr(call, "args", None) or {}
        call_id = str(getattr(call, "id", "") or "")
        signature = thought_signature if thought_signature is not None else _signature_of(call)
    if not name:
        return None
    parsed_args = args if isinstance(args, dict) else _parse_args(args)
    parsed = ToolCall(name=name, args=parsed_args, id=call_id, thought_signature=signature)
    payload: dict[str, Any] = {"name": parsed.name, "args": parsed.args}
    if parsed.id:
        payload["id"] = parsed.id
    if parsed.thought_signature is not None:
        payload["thought_signature"] = parsed.thought_signature
    return payload


def _contents(messages: list[dict[str, Any]]) -> tuple[str, list[dict[str, Any]]]:
    """Rebuild Gemini contents, keeping thought signatures on functionCall parts.

    Parallel tool results are grouped into one user turn so Vertex sees
    ``FC1+signature, FC2, FR1, FR2`` rather than interleaved call/response pairs.
    """

    system_parts: list[str] = []
    contents: list[dict[str, Any]] = []
    names_by_id: dict[str, str] = {}
    pending_tool_parts: list[dict[str, Any]] = []

    def flush_tool_parts() -> None:
        nonlocal pending_tool_parts
        if pending_tool_parts:
            contents.append({"role": "user", "parts": pending_tool_parts})
            pending_tool_parts = []

    for message in messages:
        role = message.get("role")
        if role == "tool":
            raw = message.get("content") or "{}"
            try:
                payload = json.loads(raw) if isinstance(raw, str) else raw
            except json.JSONDecodeError:
                payload = {"result": raw}
            if not isinstance(payload, dict):
                payload = {"result": payload}
            call_id = str(message.get("tool_call_id") or "")
            name = names_by_id.get(call_id, "") or "tool"
            function_response: dict[str, Any] = {"name": name, "response": payload}
            if call_id:
                function_response["id"] = call_id
            pending_tool_parts.append({"function_response": function_response})
            continue
        flush_tool_parts()
        if role == "system":
            if message.get("content"):
                system_parts.append(str(message["content"]))
            continue
        if role == "user":
            contents.append({"role": "user", "parts": [{"text": str(message.get("content") or "")}]})
            continue
        if role == "assistant":
            parts: list[dict[str, Any]] = []
            for thought in message.get("thought_parts") or []:
                if isinstance(thought, dict):
                    parts.append(_thought_part_dict(thought))
            if message.get("content"):
                text_part: dict[str, Any] = {"text": str(message["content"])}
                text_signature = _signature_of(message)
                if text_signature is not None:
                    text_part["thought_signature"] = text_signature
                parts.append(text_part)
            for call in message.get("tool_calls") or []:
                function = call.get("function") or {}
                name = str(function.get("name") or "")
                args = _parse_args(function.get("arguments") or {})
                call_id = str(call.get("id") or "")
                if call_id:
                    names_by_id[call_id] = name
                function_call: dict[str, Any] = {"name": name, "args": args}
                if call_id:
                    function_call["id"] = call_id
                part: dict[str, Any] = {"function_call": function_call}
                signature = _signature_of(call)
                if signature is not None:
                    part["thought_signature"] = signature
                parts.append(part)
            if parts:
                contents.append({"role": "model", "parts": parts})
            continue
    flush_tool_parts()
    return "\n\n".join(system_parts), contents


def _to_gemini_contents(messages: list[dict[str, Any]]) -> tuple[str, list[dict[str, Any]]]:
    return _contents(messages)


def _usage_of(response: Any) -> TokenUsage:
    meta = getattr(response, "usage_metadata", None)
    prompt = getattr(meta, "prompt_token_count", None) if meta is not None else None
    output = getattr(meta, "candidates_token_count", None) if meta is not None else None
    thoughts = getattr(meta, "thoughts_token_count", None) if meta is not None else None
    if isinstance(meta, dict):
        prompt = meta.get("prompt_token_count", prompt)
        output = meta.get("candidates_token_count", output)
        thoughts = meta.get("thoughts_token_count", meta.get("thoughtsTokenCount", thoughts))
    # Thinking tokens bill at the output rate and must count toward the spend cap.
    return TokenUsage(
        input_tokens=int(prompt or 0),
        output_tokens=int(output or 0) + int(thoughts or 0),
    )


def _finish_reason_of(response: Any) -> str:
    candidates = _attr(response, "candidates") or []
    if not candidates:
        return ""
    reason = _attr(candidates[0], "finish_reason", "finishReason")
    if reason is None:
        return ""
    name = getattr(reason, "name", None) or getattr(reason, "value", None) or reason
    return str(name).rsplit(".", 1)[-1].strip().upper()


def _text_of(response: Any) -> str:
    try:
        text = response.text
    except Exception:
        return ""
    return text if isinstance(text, str) else ""


def _calls_of(response: Any) -> list[dict[str, Any]]:
    parsed: list[dict[str, Any]] = []
    parts = _candidate_parts(response)
    if parts:
        for part in parts:
            function_call = _function_call_of(part)
            if function_call is None:
                continue
            signature = _signature_of(part)
            if signature is None:
                signature = _signature_of(function_call)
            call = _call_dict(function_call, thought_signature=signature)
            if call is not None:
                parsed.append(call)
        if parsed:
            return parsed
    calls = getattr(response, "function_calls", None) or []
    if isinstance(response, dict) and not calls:
        calls = response.get("function_calls") or []
    for call in calls:
        item = _call_dict(call)
        if item is not None:
            parsed.append(item)
    return parsed


def _thought_parts_of(response: Any) -> list[dict[str, Any]]:
    parts = []
    for part in _candidate_parts(response):
        if _is_thought_part(part):
            parts.append(_thought_part_dict(part))
    return parts


def upstream_status_of(exc: BaseException) -> str:
    for attr in ("status_code", "code", "status"):
        value = getattr(exc, attr, None)
        if isinstance(value, int):
            return str(value)
        if isinstance(value, str) and value.isdigit():
            return value
    response = getattr(exc, "response", None)
    if response is not None:
        code = getattr(response, "status_code", None)
        if isinstance(code, int):
            return str(code)
    return "unknown"


def sanitized_upstream_error(exc: BaseException) -> str:
    message = str(getattr(exc, "message", None) or exc)
    scrubbed = scrub(message)
    text = scrubbed if isinstance(scrubbed, str) else message
    return text.replace("\n", " ")[:500]


def log_upstream_llm_failure(exc: BaseException, *, provider: str, model: str) -> None:
    """Log the upstream HTTP status and a secret-safe error. Never logs headers or keys."""

    logger.error(
        "upstream llm request failed provider=%s model=%s status=%s error=%s",
        provider,
        model,
        upstream_status_of(exc),
        sanitized_upstream_error(exc),
    )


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
        thinking_level: str | None = None,
        response_mime_type: str | None = None,
    ) -> None:
        self.project = project
        self.location = location
        self.model = resolve_gemini_model(model)
        self.max_output_tokens = max(1, int(max_output_tokens))
        self.thinking_level = (thinking_level or "").strip().upper() or None
        self.response_mime_type = (response_mime_type or "").strip() or None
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
        tool_choice: str | None = None,
    ) -> GeminiResult:
        system, contents = _contents(messages)
        if not contents:
            contents = [{"role": "user", "parts": [{"text": ""}]}]
        config: dict[str, Any] = {
            "temperature": 0.2,
            "max_output_tokens": self.max_output_tokens,
        }
        if self.thinking_level:
            config["thinking_config"] = {"thinking_level": self.thinking_level}
        if self.response_mime_type:
            config["response_mime_type"] = self.response_mime_type
        if system:
            config["system_instruction"] = system
        declarations = _function_declarations(tools)
        if declarations:
            config["tools"] = [{"function_declarations": declarations}]
            if (tool_choice or "").strip().lower() == "none":
                config["tool_config"] = {"function_calling_config": {"mode": "NONE"}}
        try:
            response = await self._sdk().aio.models.generate_content(
                model=self.model,
                contents=contents,
                config=config,
            )
        except Exception as exc:
            log_upstream_llm_failure(exc, provider="gemini", model=self.model)
            raise
        return GeminiResult(
            text=_text_of(response),
            tool_calls=_calls_of(response),
            usage=_usage_of(response),
            thought_parts=_thought_parts_of(response),
            finish_reason=_finish_reason_of(response),
        )


def _chunk(
    *,
    content: str | None = None,
    tool_calls: list[Any] | None = None,
    usage: Any | None = None,
    thought_parts: list[dict[str, Any]] | None = None,
) -> Any:
    delta = SimpleNamespace(content=content, tool_calls=tool_calls, thought_parts=thought_parts)
    choices = []
    if content is not None or tool_calls or thought_parts:
        choices.append(SimpleNamespace(delta=delta, finish_reason=None))
    return SimpleNamespace(choices=choices, usage=usage)


def _tool(
    index: int,
    call_id: str,
    name: str,
    arguments: str,
    thought_signature: bytes | str | None = None,
) -> Any:
    function = SimpleNamespace(name=name, arguments=arguments)
    return SimpleNamespace(index=index, id=call_id, function=function, thought_signature=thought_signature)


class _Completions:
    def __init__(self, provider: ManagedGeminiProvider) -> None:
        self._provider = provider

    async def create(self, **kwargs: Any) -> Any:
        result = await self._provider.generate(
            kwargs.get("messages") or [],
            kwargs.get("tools"),
            kwargs.get("tool_choice"),
        )
        chunks: list[Any] = []
        if result.thought_parts:
            chunks.append(_chunk(thought_parts=result.thought_parts))
        if result.text:
            chunks.append(_chunk(content=result.text))
        for index, call in enumerate(result.tool_calls):
            chunks.append(
                _chunk(
                    tool_calls=[
                        _tool(
                            index,
                            str(call.get("id") or f"call_{index}"),
                            call["name"],
                            json.dumps(call["args"]),
                            thought_signature=call.get("thought_signature"),
                        )
                    ]
                )
            )
        usage_chunk = _chunk(
            usage=SimpleNamespace(
                prompt_tokens=result.usage.input_tokens,
                completion_tokens=result.usage.output_tokens,
            )
        )
        if result.finish_reason:
            usage_chunk.choices = [
                SimpleNamespace(
                    delta=SimpleNamespace(content=None, tool_calls=None, thought_parts=None),
                    finish_reason=result.finish_reason,
                )
            ]
        chunks.append(usage_chunk)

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


def _turn_output_tokens(settings: Any, requested: int | None) -> int:
    if requested is not None:
        return max(1, int(requested))
    configured = max(1, int(getattr(settings, "gemini_max_output_tokens", 4096) or 4096))
    from app.billing.spend_cap import turn_output_limit

    clamped = turn_output_limit.get()
    if clamped is None:
        return configured
    return max(1, min(configured, int(clamped)))


def managed_gemini_client(
    settings: Any,
    model: str | None,
    *,
    max_output_tokens: int | None = None,
    thinking_level: str | None = None,
    response_mime_type: str | None = None,
) -> ManagedGeminiClient:
    provider = ManagedGeminiProvider(
        project=settings.gcp_project,
        location=vertex_location_of(settings),
        model=model or settings.gemini_model,
        max_output_tokens=_turn_output_tokens(settings, max_output_tokens),
        thinking_level=thinking_level,
        response_mime_type=response_mime_type,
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
        except Exception as exc:
            log_upstream_llm_failure(exc, provider="gemini", model=provider.model)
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
