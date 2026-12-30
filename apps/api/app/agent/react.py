"""Stateless async ReAct loop.

Each request loads history from the store, streams one completion at a time,
and forgets the process-local loop when the response ends. Provider credentials
are read per request and are never written to logs.
"""

import json
import re
from collections.abc import AsyncIterator
from typing import Any

from app.adapters.base import Store
from app.agent.llm import log_upstream_llm_failure
from app.agent.providers import GeminiManagedProvider
from app.agent.memory import memory_prompt_block
from app.agent.tools import dispatch_tool, tool_specs_for
from app.models import MessageRecord, PaperRecord

MAX_STEPS = 6
_CITATION = re.compile(r"\[p\.\s*(\d+)\]", re.IGNORECASE)

SYSTEM_PROMPT = """You are PaperLoom, a research reading assistant sitting beside one paper.
Answer from the paper first. Use get_paper_pages and search_paper before you claim what the paper says.
Cite paper pages inline as [p. N], where N is the 1-indexed page number returned by the tools.
Never invent a page number. If the paper does not say it, say so.
web_search and x_search are for context outside the paper. Label those sources as outside the paper and do not give them [p. N] citations.
Keep answers tight and specific."""


def _messages_for_client(messages: list[dict[str, Any]], provider: str) -> list[dict[str, Any]]:
    """OpenAI-compatible providers ignore Gemini thought signatures and thought parts."""

    if provider.strip().lower() == "gemini":
        return messages
    cleaned: list[dict[str, Any]] = []
    for message in messages:
        item = {key: value for key, value in message.items() if key not in {"thought_parts", "thought_signature"}}
        calls = item.get("tool_calls")
        if calls:
            item["tool_calls"] = [
                {key: value for key, value in call.items() if key != "thought_signature"}
                for call in calls
            ]
        cleaned.append(item)
    return cleaned


def extract_citations(text: str) -> list[int]:
    pages: list[int] = []
    for match in _CITATION.finditer(text):
        page = int(match.group(1))
        if page not in pages:
            pages.append(page)
    return pages


def _system_message(paper: PaperRecord, memory_markdown: str | None = None) -> dict[str, str]:
    authors = ", ".join(paper.authors[:12]) or "Unknown"
    abstract = (paper.abstract or "").strip()
    if len(abstract) > 1500:
        abstract = abstract[:1500].rstrip() + "…"
    body = (
        f"{SYSTEM_PROMPT}\n\n"
        f"Paper id: {paper.id}\n"
        f"Title: {paper.title}\n"
        f"Authors: {authors}\n"
        f"Pages: {paper.page_count}\n"
        f"Abstract: {abstract or '(none)'}"
    )
    if memory_markdown is not None:
        body = f"{body}\n\n{memory_prompt_block(memory_markdown)}"
    return {"role": "system", "content": body}


async def iter_react_events(
    *,
    store: Store,
    paper: PaperRecord,
    history: list[MessageRecord],
    user_message: str,
    client: Any | None,
    model: str,
    provider: str,
    exa_key: str | None,
    x_token: str | None,
    memory_markdown: str | None = None,
    memory_enabled: bool = False,
    max_steps: int | None = None,
) -> AsyncIterator[tuple[str, dict[str, Any]]]:
    if provider.strip().lower() == "gemini" and client is None:
        yield "error", {"message": GeminiManagedProvider().refuse_message()}
        return
    if client is None:
        yield (
            "error",
            {"message": "Add an API key in Settings before asking PaperLoom."},
        )
        return

    tools = tool_specs_for(memory_enabled=memory_enabled)
    messages: list[dict[str, Any]] = [
        _system_message(paper, memory_markdown if memory_enabled else None)
    ]
    for item in history[-20:]:
        if item.role in {"user", "assistant"} and item.content.strip():
            messages.append({"role": item.role, "content": item.content})
    messages.append({"role": "user", "content": user_message})

    assistant_parts: list[str] = []
    input_tokens = 0
    output_tokens = 0
    reported_in = 0
    reported_out = 0

    def _unreported_usage() -> dict[str, int] | None:
        nonlocal reported_in, reported_out
        delta_in = input_tokens - reported_in
        delta_out = output_tokens - reported_out
        if delta_in <= 0 and delta_out <= 0:
            return None
        reported_in = input_tokens
        reported_out = output_tokens
        return {"input_tokens": delta_in, "output_tokens": delta_out}

    step_limit = MAX_STEPS if max_steps is None else max(1, int(max_steps))
    hit_step_limit = False
    for step in range(step_limit):
        text_parts: list[str] = []
        thought_parts: list[dict[str, Any]] = []
        tool_acc: dict[int, dict[str, Any]] = {}
        try:
            stream = await client.chat.completions.create(
                model=model,
                messages=_messages_for_client(messages, provider),
                tools=tools,
                stream=True,
                temperature=0.2,
            )
            # Finish the model call before any token is yielded. A client that
            # disconnects on the first token must already owe this step.
            async for chunk in stream:
                usage = getattr(chunk, "usage", None)
                if usage is not None:
                    input_tokens += int(getattr(usage, "prompt_tokens", 0) or 0)
                    output_tokens += int(getattr(usage, "completion_tokens", 0) or 0)
                choices = getattr(chunk, "choices", None) or []
                if not choices:
                    continue
                delta = choices[0].delta
                content = getattr(delta, "content", None)
                if content:
                    text_parts.append(content)
                    assistant_parts.append(content)
                for thought in getattr(delta, "thought_parts", None) or []:
                    if isinstance(thought, dict):
                        thought_parts.append(thought)
                for tool_call in getattr(delta, "tool_calls", None) or []:
                    index = getattr(tool_call, "index", None)
                    slot_index = 0 if index is None else int(index)
                    slot = tool_acc.setdefault(
                        slot_index,
                        {"id": "", "name": "", "arguments": "", "thought_signature": None},
                    )
                    call_id = getattr(tool_call, "id", None)
                    if call_id:
                        slot["id"] = call_id
                    signature = getattr(tool_call, "thought_signature", None)
                    if signature is not None:
                        slot["thought_signature"] = signature
                    function = getattr(tool_call, "function", None)
                    if function is None:
                        continue
                    name = getattr(function, "name", None)
                    if name:
                        slot["name"] += name
                    arguments = getattr(function, "arguments", None)
                    if arguments:
                        slot["arguments"] += arguments
        except Exception as exc:
            log_upstream_llm_failure(exc, provider=provider, model=model)
            pending = _unreported_usage()
            if pending:
                yield "usage", {"model": model, **pending}
            yield "error", {"message": "The model request failed."}
            return

        pending = _unreported_usage()
        if pending:
            yield "usage", {"model": model, **pending}
        for text in text_parts:
            yield "token", {"text": text}

        ordered = [tool_acc[index] for index in sorted(tool_acc)]
        if not ordered:
            break

        message_calls = []
        for index, tool_call in enumerate(ordered):
            if not tool_call["id"]:
                tool_call["id"] = f"call_{step}_{index}"
            payload = {
                "id": tool_call["id"],
                "type": "function",
                "function": {
                    "name": tool_call["name"],
                    "arguments": tool_call["arguments"] or "{}",
                },
            }
            if tool_call.get("thought_signature") is not None:
                payload["thought_signature"] = tool_call["thought_signature"]
            message_calls.append(payload)
        assistant_message: dict[str, Any] = {
            "role": "assistant",
            "content": "".join(text_parts) or None,
            "tool_calls": message_calls,
        }
        if thought_parts:
            assistant_message["thought_parts"] = thought_parts
        messages.append(assistant_message)
        for tool_call in ordered:
            try:
                parsed = json.loads(tool_call["arguments"] or "{}")
            except json.JSONDecodeError:
                parsed = {}
            if not isinstance(parsed, dict):
                parsed = {}
            yield (
                "tool_start",
                {"id": tool_call["id"], "tool": tool_call["name"], "args": parsed},
            )
            result = await dispatch_tool(
                tool_call["name"],
                parsed,
                store=store,
                paper_id=paper.id,
                exa_key=exa_key,
                x_token=x_token,
                memory_enabled=memory_enabled,
            )
            yield (
                "tool_result",
                {"id": tool_call["id"], "tool": tool_call["name"], "result": result},
            )
            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": tool_call["id"],
                    "content": json.dumps(result)[:12000],
                }
            )
        if step == step_limit - 1 and ordered:
            hit_step_limit = True

    text = "".join(assistant_parts)
    if hit_step_limit and not text.strip():
        text = (
            "I stopped after the step limit for this turn. "
            "Ask again to continue from the pages already read."
        )
        yield "token", {"text": text}
        assistant_parts.append(text)
    pending = _unreported_usage()
    if pending:
        yield "usage", pending
    yield "citations", {"pages": extract_citations(text)}
