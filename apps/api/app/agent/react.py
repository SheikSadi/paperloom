"""Stateless async ReAct loop.

Each request loads history from the store, streams one completion at a time,
and forgets the process-local loop when the response ends. Provider credentials
are read per request and are never written to logs.
"""

import base64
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
STEP_LIMIT_PAUSE = (
    "I paused after using my steps. The work above is saved. "
    "Continue to keep going from this progress."
)
CONTINUE_MESSAGE = "Continue"
_CITATION = re.compile(r"\[p\.\s*(\d+)\]", re.IGNORECASE)
_SIGNATURE_KEY = "__b64__"
STEP_LIMIT_NOTICE = STEP_LIMIT_PAUSE
TRUNCATED_NOTICE = "This answer was cut off because it reached the length limit for this turn."
FINAL_STEP_INSTRUCTION = (
    "This is the last step of this turn. Do not call tools. "
    "Answer now from the paper text already in this conversation. "
    "Cite paper pages inline as [p. N]."
)
_TRUNCATED_REASONS = {"MAX_TOKENS", "LENGTH", "MAX_OUTPUT_TOKENS"}

SYSTEM_PROMPT = """You are PaperLoom, a research reading assistant sitting beside one paper.
Answer from the paper first. Use get_paper_pages and search_paper before you claim what the paper says.
Cite paper pages inline as [p. N], where N is the 1-indexed page number returned by the tools.
Never invent a page number. If the paper does not say it, say so.
web_search and x_search are for context outside the paper. Label those sources as outside the paper and do not give them [p. N] citations.
Keep answers tight and specific.
If a previous turn paused at the step limit, use the saved tool results and finish the answer. Repeat a search or page read only when a needed result is missing."""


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


def estimate_tokens(text: str) -> int:
    """Upper bound on tokens: a token covers at least one UTF-8 byte."""

    return len(text.encode("utf-8"))


def tool_declaration_tokens(tools: list[dict[str, Any]] | None) -> int:
    if not tools:
        return 0
    return estimate_tokens(json.dumps(tools, ensure_ascii=False, separators=(",", ":")))


def _messages_tokens(messages: list[dict[str, Any]]) -> int:
    total = 0
    for message in messages:
        total += estimate_tokens(str(message.get("content") or ""))
        for call in message.get("tool_calls") or []:
            function = call.get("function") or {}
            total += estimate_tokens(str(function.get("name") or ""))
            total += estimate_tokens(str(function.get("arguments") or ""))
    return total


def _finish_reason(chunk: Any) -> str:
    choices = getattr(chunk, "choices", None) or []
    if not choices:
        return ""
    reason = getattr(choices[0], "finish_reason", None)
    if reason is None:
        return ""
    name = getattr(reason, "name", None) or getattr(reason, "value", None) or reason
    return str(name).rsplit(".", 1)[-1].strip().upper()


async def _preload_pages(
    store: Store,
    paper: PaperRecord,
    query: str,
    messages: list[dict[str, Any]],
    input_token_budget: int,
    tools: list[dict[str, Any]] | None = None,
) -> None:
    """Load search hits, or the first pages, without exceeding the reserved input tokens."""

    heading = "Paper pages already loaded for this question:\n\n"
    reserved = (
        _messages_tokens(messages)
        + estimate_tokens(FINAL_STEP_INSTRUCTION)
        + tool_declaration_tokens(tools)
        + estimate_tokens(heading)
    )
    remaining = max(0, int(input_token_budget) - reserved)
    pages: list[int] = []
    hits = await store.search_chunks(paper.id, query, top_k=5)
    for hit in hits:
        page = int(getattr(hit, "page", 0) or 0)
        if page > 0 and page not in pages:
            pages.append(page)
    if not pages:
        pages = list(range(1, min(max(1, int(paper.page_count or 1)), 3) + 1))
    blocks: list[str] = []
    for page_no in pages:
        if remaining <= 0:
            break
        fetched = await store.get_pages(paper.id, page_no, page_no)
        if not fetched:
            continue
        markdown = (fetched[0].markdown or "").strip()
        plain = (fetched[0].text or "").strip()
        body = markdown if estimate_tokens(markdown) >= estimate_tokens(plain) else plain
        if not body:
            continue
        header = f"[p. {page_no}]\n"
        separator = "\n\n" if blocks else ""
        room = remaining - estimate_tokens(separator) - estimate_tokens(header)
        if room <= 0:
            break
        clipped = body
        while clipped and estimate_tokens(clipped) > room:
            clipped = clipped[:-1]
        clipped = clipped.rstrip()
        if not clipped:
            break
        block = header + clipped
        blocks.append(block)
        remaining -= estimate_tokens(separator + block)
    if not blocks:
        messages.append(
            {
                "role": "user",
                "content": "No paper text is available for this question. Do not cite pages.",
            }
        )
        return
    messages.append({"role": "user", "content": heading + "\n\n".join(blocks)})


def extract_citations(text: str, page_count: int | None = None) -> list[int]:
    pages: list[int] = []
    limit = None if page_count is None else max(0, int(page_count))
    for match in _CITATION.finditer(text):
        page = int(match.group(1))
        if page < 1:
            continue
        if limit is not None and page > limit:
            continue
        if page not in pages:
            pages.append(page)
    return pages


def encode_signature(value: Any) -> Any:
    """Store Gemini thought signatures as JSON-safe base64."""

    if isinstance(value, bytes):
        return {_SIGNATURE_KEY: base64.b64encode(value).decode("ascii")}
    return value


def decode_signature(value: Any) -> Any:
    if isinstance(value, dict) and _SIGNATURE_KEY in value:
        try:
            return base64.b64decode(str(value[_SIGNATURE_KEY]))
        except (ValueError, TypeError):
            return None
    return value


def encode_thought_parts(parts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    encoded: list[dict[str, Any]] = []
    for part in parts:
        item = dict(part)
        if "thought_signature" in item:
            item["thought_signature"] = encode_signature(item["thought_signature"])
        encoded.append(item)
    return encoded


def decode_thought_parts(parts: Any) -> list[dict[str, Any]]:
    decoded: list[dict[str, Any]] = []
    if not isinstance(parts, list):
        return decoded
    for part in parts:
        if not isinstance(part, dict):
            continue
        item = dict(part)
        if "thought_signature" in item:
            signature = decode_signature(item["thought_signature"])
            if signature is None:
                item.pop("thought_signature", None)
            else:
                item["thought_signature"] = signature
        decoded.append(item)
    return decoded


def is_step_limit_pause(message: MessageRecord) -> bool:
    """True when a turn stopped at MAX_STEPS, including legacy empty saves."""

    if message.role != "assistant":
        return False
    text = message.content.strip()
    if STEP_LIMIT_PAUSE in text:
        return True
    return not text and bool(message.tool_trace)


def public_tool_trace(trace: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Drop replay-only Gemini fields before a thread is sent to the browser."""

    hidden = {"thought_signature", "thought_parts", "step"}
    cleaned: list[dict[str, Any]] = []
    for item in trace:
        cleaned.append({key: value for key, value in item.items() if key not in hidden})
    return cleaned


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


def _replay_tool_trace(messages: list[dict[str, Any]], trace: list[dict[str, Any]]) -> None:
    """Rebuild assistant tool calls and tool results from a saved trace."""

    groups: dict[int, list[dict[str, Any]]] = {}
    order: list[int] = []
    for index, item in enumerate(trace):
        raw_step = item.get("step")
        step = raw_step if isinstance(raw_step, int) else index
        if step not in groups:
            groups[step] = []
            order.append(step)
        groups[step].append(item)

    for step in order:
        calls = groups[step]
        message_calls: list[dict[str, Any]] = []
        thought_parts: list[dict[str, Any]] = []
        for offset, item in enumerate(calls):
            call_id = str(item.get("id") or f"replay_{step}_{offset}")
            args = item.get("args") if isinstance(item.get("args"), dict) else {}
            payload: dict[str, Any] = {
                "id": call_id,
                "type": "function",
                "function": {
                    "name": str(item.get("tool") or ""),
                    "arguments": json.dumps(args),
                },
            }
            signature = decode_signature(item.get("thought_signature"))
            if signature is not None:
                payload["thought_signature"] = signature
            message_calls.append(payload)
            if not thought_parts:
                thought_parts = decode_thought_parts(item.get("thought_parts"))
        assistant_message: dict[str, Any] = {
            "role": "assistant",
            "content": None,
            "tool_calls": message_calls,
        }
        if thought_parts:
            assistant_message["thought_parts"] = thought_parts
        messages.append(assistant_message)
        for offset, item in enumerate(calls):
            call_id = str(item.get("id") or f"replay_{step}_{offset}")
            result = item.get("result")
            if result is None:
                result = {}
            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": call_id,
                    "content": json.dumps(result)[:12000],
                }
            )


def history_messages(history: list[MessageRecord]) -> list[dict[str, Any]]:
    """Turn stored thread rows into ReAct messages, replaying paused tool work."""

    messages: list[dict[str, Any]] = []
    for item in history[-20:]:
        if item.role == "user" and item.content.strip():
            messages.append({"role": "user", "content": item.content})
            continue
        if item.role != "assistant":
            continue
        if is_step_limit_pause(item):
            _replay_tool_trace(messages, item.tool_trace)
        if item.content.strip():
            messages.append({"role": "assistant", "content": item.content})
    return messages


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
    input_token_budget: int | None = None,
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
    messages.extend(history_messages(history))
    messages.append({"role": "user", "content": user_message})
    step_limit = MAX_STEPS if max_steps is None else max(1, int(max_steps))
    if step_limit == 1:
        budget = 24_576 if input_token_budget is None else max(1, int(input_token_budget))
        await _preload_pages(store, paper, user_message, messages, budget, tools)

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

    hit_step_limit = False
    truncated = False
    for step in range(step_limit):
        text_parts: list[str] = []
        thought_parts: list[dict[str, Any]] = []
        tool_acc: dict[int, dict[str, Any]] = {}
        final_step = step == step_limit - 1
        step_messages = list(messages)
        if final_step:
            step_messages.append({"role": "user", "content": FINAL_STEP_INSTRUCTION})
        try:
            stream = await client.chat.completions.create(
                model=model,
                messages=_messages_for_client(step_messages, provider),
                tools=tools,
                tool_choice="none" if final_step else "auto",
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
                if _finish_reason(chunk) in _TRUNCATED_REASONS:
                    truncated = True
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
        if final_step:
            if ordered or not "".join(text_parts).strip():
                hit_step_limit = True
            break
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
        encoded_thoughts = encode_thought_parts(thought_parts) if thought_parts else []
        for index, tool_call in enumerate(ordered):
            try:
                parsed = json.loads(tool_call["arguments"] or "{}")
            except json.JSONDecodeError:
                parsed = {}
            if not isinstance(parsed, dict):
                parsed = {}
            start_payload: dict[str, Any] = {
                "id": tool_call["id"],
                "tool": tool_call["name"],
                "args": parsed,
                "step": step,
            }
            signature = encode_signature(tool_call.get("thought_signature"))
            if signature is not None:
                start_payload["thought_signature"] = signature
            if index == 0 and encoded_thoughts:
                start_payload["thought_parts"] = encoded_thoughts
            yield ("tool_start", start_payload)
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
    text = "".join(assistant_parts)
    notices: list[str] = []
    if hit_step_limit:
        notices.append(STEP_LIMIT_NOTICE)
    if truncated:
        notices.append(TRUNCATED_NOTICE)
    if notices:
        notice = ("\n\n" if text.strip() else "") + "\n\n".join(notices)
        text = f"{text}{notice}" if text.strip() else notice.strip()
        yield "token", {"text": notice}
    pending = _unreported_usage()
    if pending:
        yield "usage", pending
    yield "citations", {"pages": extract_citations(text, paper.page_count)}
