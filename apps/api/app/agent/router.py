"""SSE chat endpoint. The process keeps no agent session between requests."""

import asyncio
import json
import logging
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from app.adapters.base import AdapterNotReady
from app.agent.access import authorize_managed_gemini
from app.agent.react import iter_react_events
from app.settings.defaults import resolve_model, resolve_provider
from app.billing.metering import actual_turn_microusd, count_upstream_tools, open_credit_reservation, platform_tools, turn_priced_at
from app.billing.spend_cap import (
    HOLD_INPUT_TOKENS_PER_STEP,
    open_managed_spend_hold,
    prices_stored_on_hold,
    settle_managed_spend_hold,
    turn_step_limit,
)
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


class SuggestionIn(BaseModel):
    paper_id: str
    kind: str = Field(pattern="^(opening|followup)$")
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
        if "step" in item:
            merged[tool_id]["step"] = item["step"]
        if item.get("thought_signature") is not None:
            merged[tool_id]["thought_signature"] = item["thought_signature"]
        if item.get("thought_parts"):
            merged[tool_id]["thought_parts"] = item["thought_parts"]
    return [merged[tool_id] for tool_id in order]


async def _llm_client(
    services: Services,
    *,
    provider: str,
    model: str,
    base_url: str,
):
    """Build the client for a turn config that was already read.

    Provider and model are not read again. A settings write during the turn
    cannot switch an OpenAI request onto managed Gemini after the quota check.
    """

    api_key = await services.vault.get("llm.api_key")
    exa_key = await services.vault.get("exa.api_key")
    x_token = await services.vault.get("x.bearer_token")
    if provider == "gemini":
        if services.settings.storage != "gcp":
            return provider, model, None, exa_key, x_token
        from app.agent.llm import managed_gemini_client

        client = managed_gemini_client(services.settings, model)
        return "gemini", client.model, client, exa_key, x_token
    from app.agent.openai_compat import placeholder_api_key

    resolved_key = placeholder_api_key(api_key, storage=services.settings.storage, base_url=base_url)
    if not resolved_key:
        return provider, model, None, exa_key, x_token
    client = await build_openai_client(
        base_url,
        resolved_key,
        allow_local=services.settings.storage == "local",
    )
    return provider, model, client, exa_key, x_token


def _consumed(holder: dict[str, Any]) -> tuple[int, int, int, int]:
    web_calls, x_calls = count_upstream_tools(
        holder["trace_events"],
        web=bool(holder["web_billable"]),
        x_search=bool(holder["x_billable"]),
    )
    return int(holder["input_tokens"]), int(holder["output_tokens"]), web_calls, x_calls


async def _hold_prices(services: Services, holder: dict[str, Any]) -> dict[str, tuple[int, int]] | None:
    hold_id = holder.get("spend_hold_id")
    reader = getattr(getattr(services, "billing", None), "get_managed_spend_hold", None)
    if not hold_id or reader is None:
        return None
    try:
        hold = await reader(str(hold_id))
    except Exception:
        return None
    return prices_stored_on_hold(hold, str(holder.get("model") or ""))


async def _settle_reservation(services: Services, holder: dict[str, Any], *, release_reason: str) -> None:
    """Reconcile a hold that already spent tokens or tools. Otherwise refund it."""

    reservation_id = holder.get("reservation_id")
    if not reservation_id or holder.get("settled"):
        return
    input_tokens, output_tokens, web_calls, x_calls = _consumed(holder)
    meta = {
        "paper_id": holder.get("paper_id") or "",
        "kind": "agent_turn",
        "model": holder.get("model") or "",
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "web_search_calls": web_calls,
        "x_search_calls": x_calls,
        "partial": True,
    }
    try:
        if input_tokens > 0 or output_tokens > 0 or web_calls > 0 or x_calls > 0:
            cost = actual_turn_microusd(
                services,
                model=str(holder.get("model") or ""),
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                web_calls=web_calls,
                x_calls=x_calls,
                prices=await _hold_prices(services, holder),
            )
            meta["cost_microusd"] = cost
            await services.billing.reconcile_reservation(
                holder["billing_uid"],
                reservation_id,
                cost,
                meta,
            )
        else:
            await services.billing.release_reservation(holder["billing_uid"], reservation_id, release_reason)
        holder["settled"] = True
    except AdapterNotReady:
        holder["settled"] = True
        logger.info("billing ledger not ready; turn was not metered")
    except Exception:
        logger.info("credit reservation settle failed")


@router.post("/agent/chat")
async def chat(body: ChatIn, services: Services = Depends(get_services)) -> StreamingResponse:
    paper = await services.store.get_paper(body.paper_id)
    if paper is None:
        raise HTTPException(status_code=404, detail="Paper not found.")
    provider_name = resolve_provider(await services.vault.get("llm.provider"), services.settings.storage)
    requested_model = resolve_model(
        await services.vault.get("llm.model"),
        provider=provider_name,
        settings=services.settings,
    )
    base_url = (await services.vault.get("llm.base_url") or services.settings.default_base_url).strip()
    resolved_model = requested_model
    reservation_id: str | None = None
    spend_hold_id: str | None = None
    billing_uid = current_uid.get() or ""
    web_billable = False
    x_billable = False
    if provider_name == "gemini" and services.settings.storage == "gcp":
        # Hold managed spend before the daily quota so a cap rejection does not
        # burn a free turn.
        spend_hold_id = await open_managed_spend_hold(services, model=requested_model, kind="managed_turn")
        billing_uid = require_uid()
        try:
            resolved_model = await authorize_managed_gemini(services, requested_model)
            web_billable, x_billable = await platform_tools(services)
            reservation_id = await open_credit_reservation(services, resolved_model)
        except Exception:
            await settle_managed_spend_hold(
                services,
                billing_uid,
                spend_hold_id,
                0,
                release=True,
                reason="managed_turn_refused",
            )
            raise
        if reservation_id:
            billing_uid = require_uid()

    holder: dict[str, Any] = {
        "client": None,
        "settled": reservation_id is None,
        "spend_settled": spend_hold_id is None,
        "reservation_id": reservation_id,
        "spend_hold_id": spend_hold_id,
        "billing_uid": billing_uid,
        "input_tokens": 0,
        "output_tokens": 0,
        "model": resolved_model,
        "trace_events": [],
        "web_billable": web_billable,
        "x_billable": x_billable,
        "paper_id": paper.id,
        "priced_at": turn_priced_at.get(),
    }

    async def events():
        try:
            async for frame in _events():
                yield frame
        finally:
            await _finish_chat(services, holder)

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
        memory = await services.store.get_memory()
        memory_enabled = bool(memory.personalization)
        # A failed turn can leave the same user line at the end of the thread.
        # Reloading or retrying must not persist that line a second time.
        if history and history[-1].role == "user" and history[-1].content == body.message:
            history = history[:-1]
        else:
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
            provider, model, client, exa_key, x_token = await _llm_client(
                services,
                provider=provider_name,
                model=resolved_model,
                base_url=base_url,
            )
            holder["client"] = client
            holder["model"] = model
        except SSRFError as exc:
            detail = str(exc)
            await services.store.add_message(
                MessageRecord(
                    id=new_id("m"),
                    thread_id=thread_id,
                    role="assistant",
                    content=detail,
                    created_at=utcnow_iso(),
                )
            )
            yield sse("error", {"message": detail})
            yield sse("done", {"ok": False, "thread_id": thread_id})
            return

        parts: list[str] = []
        trace_events: list[dict[str, Any]] = []
        citations: list[int] = []
        input_tokens = 0
        output_tokens = 0
        failed = False
        error_text = ""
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
            memory_markdown=memory.markdown if memory_enabled else None,
            memory_enabled=memory_enabled,
            max_steps=turn_step_limit.get(),
            input_token_budget=HOLD_INPUT_TOKENS_PER_STEP,
        ):
            if event == "usage":
                # Record the step before any token from it is written to the client.
                delta_in = int(data.get("input_tokens") or 0)
                delta_out = int(data.get("output_tokens") or 0)
                input_tokens += delta_in
                output_tokens += delta_out
                holder["input_tokens"] += delta_in
                holder["output_tokens"] += delta_out
                if data.get("model"):
                    holder["model"] = str(data["model"])
                continue
            if event == "token":
                parts.append(str(data.get("text") or ""))
            elif event in {"tool_start", "tool_result"}:
                # A billable tool is on the holder before its SSE frame is sent.
                trace_events.append(data)
                holder["trace_events"].append(data)
            elif event == "citations":
                citations = list(data.get("pages") or [])
            elif event == "error":
                failed = True
                error_text = str(data.get("message") or "The assistant stopped.")
            yield sse(event, data)

        content = "".join(parts).strip()
        trace = _merge_trace(trace_events)
        message_id = None
        if not content and not trace and failed:
            content = error_text or "The assistant stopped."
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
        input_tokens, output_tokens, web_calls, x_calls = _consumed(holder)
        usage_meta = {
            "chars_out": len(content),
            "tools": len(trace),
            "paper_id": paper.id,
            "kind": "agent_turn",
            "model": holder["model"],
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "web_search_calls": web_calls,
            "x_search_calls": x_calls,
        }
        cost = actual_turn_microusd(
            services,
            model=str(holder["model"] or ""),
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            web_calls=web_calls,
            x_calls=x_calls,
            prices=await _hold_prices(services, holder),
        )
        usage_meta["cost_microusd"] = cost
        try:
            if reservation_id:
                if failed:
                    await _settle_reservation(services, holder, release_reason="provider_error")
                else:
                    usage_meta["partial"] = False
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
                        model=str(holder["model"] or model),
                        input_tokens=input_tokens,
                        output_tokens=output_tokens,
                        metadata=usage_meta,
                    )
                )
        except AdapterNotReady:
            holder["settled"] = True
            logger.info("billing ledger not ready; turn was not metered")
        await _settle_spend_hold(
            services,
            holder,
            release_reason="provider_error" if failed else "settled",
        )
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


@router.post("/agent/suggestions")
async def suggestions(body: SuggestionIn, services: Services = Depends(get_services)) -> dict[str, Any]:
    paper = await services.store.get_paper(body.paper_id)
    if paper is None:
        raise HTTPException(status_code=404, detail="Paper not found.")
    from app.agent.suggestions import generate_suggestions

    return await generate_suggestions(
        services,
        paper=paper,
        kind=body.kind,
        thread_id=body.thread_id,
    )


async def _settle_spend_hold(services: Services, holder: dict[str, Any], *, release_reason: str) -> None:
    """Record managed Vertex spend against the per-user and global ceilings."""

    hold_id = holder.get("spend_hold_id")
    if not hold_id or holder.get("spend_settled"):
        return
    input_tokens, output_tokens, web_calls, x_calls = _consumed(holder)
    spent = input_tokens > 0 or output_tokens > 0 or web_calls > 0 or x_calls > 0
    cost = 0
    if spent:
        cost = actual_turn_microusd(
            services,
            model=str(holder.get("model") or ""),
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            web_calls=web_calls,
            x_calls=x_calls,
            prices=await _hold_prices(services, holder),
        )
    await settle_managed_spend_hold(
        services,
        str(holder.get("billing_uid") or ""),
        str(hold_id),
        cost,
        release=not spent,
        reason=release_reason,
    )
    holder["spend_settled"] = True


async def _finish_chat(services: Services, holder: dict[str, Any]) -> None:
    """Close the model client and settle credits even if the SSE task is cancelled."""

    async def _cleanup() -> None:
        client = holder.get("client")
        if client is not None:
            try:
                await client.close()
            except Exception:
                logger.info("model client close failed")
            holder["client"] = None
        await _settle_reservation(services, holder, release_reason="client_disconnect")
        await _settle_spend_hold(services, holder, release_reason="client_disconnect")

    task = asyncio.create_task(_cleanup())
    try:
        await asyncio.shield(task)
    except asyncio.CancelledError:
        await task
        raise
