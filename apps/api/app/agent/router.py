"""SSE chat endpoint. The process keeps no agent session between requests."""

import json
import logging
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from app.adapters.base import AdapterNotReady
from app.agent.access import authorize_managed_gemini
from app.agent.react import iter_react_events
from app.billing.metering import actual_turn_microusd, count_upstream_tools, open_credit_reservation, platform_tools
from app.clock import utcnow_iso
from app.factory import Services, get_services
from app.models import MessageRecord, ThreadRecord, UsageEvent
from app.papers.service import new_id
from app.security.http import build_openai_client
from app.security.identity import current_uid, require_uid
from app.security.ssrf import SSRFError

logger = logging.getLogger(__name__)
router = APIRouter(tags=["agent"])


class ChatIn(BaseModel):
    paper_id: str
    message: str = Field(min_length=1, max_length=20000)
    thread_id: str | None = None


def sse(event: str, data: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


def _merge_trace(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    merged: dict[str, dict[str, Any]] = {}
    order: list[str] = []
    for item in events:
        tool_id = str(item.get("id") or "")
        if tool_id not in merged:
            order.append(tool_id)
            merged[tool_id] = {
                "id": tool_id,
                "tool": item.get("tool"),
                "args": item.get("args") or {},
                "status": "running",
            }
        if "result" in item:
            merged[tool_id]["result"] = item["result"]
            merged[tool_id]["status"] = "done"
        if item.get("args"):
            merged[tool_id]["args"] = item["args"]
    return [merged[tool_id] for tool_id in order]


async def _llm_client(services: Services):
    provider = (await services.vault.get("llm.provider") or "openai").strip().lower()
    base_url = (await services.vault.get("llm.base_url") or services.settings.default_base_url).strip()
    model = (await services.vault.get("llm.model") or services.settings.default_model).strip()
    api_key = await services.vault.get("llm.api_key")
    exa_key = await services.vault.get("exa.api_key")
    x_token = await services.vault.get("x.bearer_token")
    if provider == "gemini":
        if services.settings.storage != "gcp":
            return provider, model, None, exa_key, x_token
        from app.agent.llm import managed_gemini_client

        client = managed_gemini_client(services.settings, model)
        return "gemini", client.model, client, exa_key, x_token
    if not api_key:
        return provider, model, None, exa_key, x_token
    client = await build_openai_client(base_url, api_key)
    return provider, model, client, exa_key, x_token


@router.post("/agent/chat")
async def chat(body: ChatIn, services: Services = Depends(get_services)) -> StreamingResponse:
    paper = await services.store.get_paper(body.paper_id)
    if paper is None:
        raise HTTPException(status_code=404, detail="Paper not found.")
    provider_name = (await services.vault.get("llm.provider") or "openai").strip().lower()
    reservation_id: str | None = None
    billing_uid = current_uid.get() or ""
    web_billable = False
    x_billable = False
    if provider_name == "gemini" and services.settings.storage == "gcp":
        requested = (await services.vault.get("llm.model") or services.settings.default_model).strip()
        resolved = await authorize_managed_gemini(services, requested)
        web_billable, x_billable = await platform_tools(services)
        reservation_id = await open_credit_reservation(services, resolved)
        if reservation_id:
            billing_uid = require_uid()

    holder: dict[str, Any] = {"client": None, "settled": reservation_id is None}

    async def events():
        try:
            async for frame in _events():
                yield frame
        finally:
            client = holder["client"]
            if client is not None:
                await client.close()
            if reservation_id and not holder["settled"]:
                try:
                    await services.billing.release_reservation(billing_uid, reservation_id, "turn_failed")
                except Exception:
                    logger.info("credit reservation release failed")
                holder["settled"] = True

    async def _events():
        thread_id = body.thread_id
        if thread_id:
            thread = await services.store.get_thread(thread_id)
            if thread is None or thread.paper_id != paper.id:
                yield sse("error", {"message": "Thread not found for this paper."})
                yield sse("done", {"ok": False, "thread_id": thread_id})
                return
        else:
            thread_id = new_id("t")
            title = body.message.strip().replace("\n", " ")[:80] or "New thread"
            await services.store.create_thread(
                ThreadRecord(
                    id=thread_id,
                    paper_id=paper.id,
                    title=title,
                    created_at=utcnow_iso(),
                )
            )
        history = await services.store.list_messages(thread_id)
        await services.store.add_message(
            MessageRecord(
                id=new_id("m"),
                thread_id=thread_id,
                role="user",
                content=body.message,
                created_at=utcnow_iso(),
            )
        )
        try:
            provider, model, client, exa_key, x_token = await _llm_client(services)
            holder["client"] = client
        except SSRFError as exc:
            yield sse("error", {"message": str(exc)})
            yield sse("done", {"ok": False, "thread_id": thread_id})
            return

        parts: list[str] = []
        trace_events: list[dict[str, Any]] = []
        citations: list[int] = []
        input_tokens = 0
        output_tokens = 0
        failed = False
        async for event, data in iter_react_events(
            store=services.store,
            paper=paper,
            history=history,
            user_message=body.message,
            client=client,
            model=model,
            provider=provider,
            exa_key=exa_key,
            x_token=x_token,
        ):
            if event == "token":
                parts.append(str(data.get("text") or ""))
            elif event in {"tool_start", "tool_result"}:
                trace_events.append(data)
            elif event == "citations":
                citations = list(data.get("pages") or [])
            elif event == "usage":
                input_tokens += int(data.get("input_tokens") or 0)
                output_tokens += int(data.get("output_tokens") or 0)
                continue
            elif event == "error":
                failed = True
            yield sse(event, data)

        content = "".join(parts).strip()
        trace = _merge_trace(trace_events)
        message_id = None
        if content or trace:
            message_id = new_id("m")
            await services.store.add_message(
                MessageRecord(
                    id=message_id,
                    thread_id=thread_id,
                    role="assistant",
                    content=content,
                    created_at=utcnow_iso(),
                    citations=citations,
                    tool_trace=trace,
                )
            )
        web_calls, x_calls = count_upstream_tools(trace_events, web=web_billable, x_search=x_billable)
        usage_meta = {
            "chars_out": len(content),
            "tools": len(trace),
            "paper_id": paper.id,
            "kind": "agent_turn",
            "model": model,
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "web_search_calls": web_calls,
            "x_search_calls": x_calls,
        }
        try:
            if reservation_id:
                if failed:
                    await services.billing.release_reservation(billing_uid, reservation_id, "provider_error")
                else:
                    cost = actual_turn_microusd(
                        services,
                        model=model,
                        input_tokens=input_tokens,
                        output_tokens=output_tokens,
                        web_calls=web_calls,
                        x_calls=x_calls,
                    )
                    usage_meta["cost_microusd"] = cost
                    await services.billing.reconcile_reservation(
                        billing_uid,
                        reservation_id,
                        cost,
                        usage_meta,
                    )
                holder["settled"] = True
            else:
                await services.billing.record(
                    UsageEvent(
                        subject=current_uid.get() or paper.id,
                        kind="agent_turn",
                        model=model,
                        input_tokens=input_tokens,
                        output_tokens=output_tokens,
                        metadata=usage_meta,
                    )
                )
        except AdapterNotReady:
            logger.info("billing ledger not ready; turn was not metered")
        yield sse(
            "done",
            {
                "ok": not failed,
                "thread_id": thread_id,
                "message_id": message_id,
            },
        )

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
