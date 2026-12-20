"""ReAct tools. paper_id always comes from the request, not the model.

``update_user_memory`` is offered only while personalization is on. It writes
the current user's Markdown memory and cannot change settings or keys.
"""

import hashlib
import json
import logging

import httpx

from app.adapters.base import Store
from app.agent.memory import MemoryConflict, MemoryEmptyRewrite, MemoryTooLarge, write_memory_markdown

logger = logging.getLogger(__name__)

UNCONFIGURED_EXA = (
    "Exa web search is not configured. Add EXA_API_KEY in Settings (local mode) or the environment."
)
UNCONFIGURED_X = (
    "X search is not configured. Add X_BEARER_TOKEN in Settings (local mode) or the environment."
)
X_CACHE_TTL_SECONDS = 6 * 60 * 60
MAX_PAGE_SPAN = 8

TOOL_SPECS: list[dict] = [
    {
        "type": "function",
        "function": {
            "name": "get_paper_pages",
            "description": (
                "Read a contiguous range of pages from the current paper. "
                "Pages are 1-indexed. At most 8 pages are returned per call."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "paper_id": {"type": "string"},
                    "start_page": {"type": "integer"},
                    "end_page": {"type": "integer"},
                },
                "required": ["paper_id", "start_page", "end_page"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_paper",
            "description": (
                "Search the current paper's page-indexed chunks with BM25. "
                "Returns short passages and their page numbers."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "paper_id": {"type": "string"},
                    "query": {"type": "string"},
                    "top_k": {"type": "integer", "default": 5},
                },
                "required": ["paper_id", "query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "web_search",
            "description": "Search the web with Exa for context outside the paper.",
            "parameters": {
                "type": "object",
                "properties": {"query": {"type": "string"}},
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "x_search",
            "description": (
                "Search recent public posts on X. Results are cached for 6 hours per paper."
            ),
            "parameters": {
                "type": "object",
                "properties": {"query": {"type": "string"}},
                "required": ["query"],
            },
        },
    },
]

MEMORY_TOOL_SPEC: dict = {
    "type": "function",
    "function": {
        "name": "update_user_memory",
        "description": (
            "Replace the reader's persistent Markdown memory when they reveal lasting "
            "research interests, background, or goals. Do not store secrets or API keys. "
            "This tool can only update that memory document."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "markdown": {
                    "type": "string",
                    "description": "The full replacement Markdown for the reader's memory.",
                }
            },
            "required": ["markdown"],
        },
    },
}


def tool_specs_for(*, memory_enabled: bool) -> list[dict]:
    specs = list(TOOL_SPECS)
    if memory_enabled:
        specs.append(MEMORY_TOOL_SPEC)
    return specs


async def dispatch_tool(
    name: str,
    args: dict,
    *,
    store: Store,
    paper_id: str,
    exa_key: str | None,
    x_token: str | None,
    memory_enabled: bool = False,
) -> dict:
    try:
        if name == "get_paper_pages":
            start = int(args.get("start_page") or 1)
            end = int(args.get("end_page") or start)
            return await get_paper_pages(store, paper_id, start, end)
        if name == "search_paper":
            query = str(args.get("query") or "")
            top_k = int(args.get("top_k") or 5)
            return await search_paper(store, paper_id, query, top_k)
        if name == "web_search":
            return await web_search(str(args.get("query") or ""), exa_key)
        if name == "x_search":
            return await x_search(store, paper_id, str(args.get("query") or ""), x_token)
        if name == "update_user_memory":
            if not memory_enabled:
                return {"error": "Personalization is off, so memory was not updated."}
            markdown = args.get("markdown")
            if not isinstance(markdown, str):
                return {"error": "Memory must be Markdown text."}
            try:
                saved = await write_memory_markdown(store, markdown)
            except MemoryTooLarge as exc:
                return {"error": str(exc)}
            except MemoryEmptyRewrite as exc:
                return {"error": str(exc)}
            except MemoryConflict:
                return {"error": "Memory changed before this update could be saved. Read it again and retry."}
            return {
                "ok": True,
                "chars": len(saved.markdown),
                "updated_at": saved.updated_at,
            }
    except (ValueError, TypeError):
        return {"error": "Tool arguments were not valid."}
    return {"error": f"Unknown tool '{name}'."}


async def get_paper_pages(store: Store, paper_id: str, start_page: int, end_page: int) -> dict:
    if start_page > end_page:
        start_page, end_page = end_page, start_page
    start_page = max(1, start_page)
    if end_page - start_page + 1 > MAX_PAGE_SPAN:
        end_page = start_page + MAX_PAGE_SPAN - 1
    pages = await store.get_pages(paper_id, start_page, end_page)
    rendered = []
    for page in pages:
        body = page.markdown.strip() or "(no extractable text on this page)"
        rendered.append({"page": page.page, "markdown": body[:8000]})
    if not rendered:
        return {"pages": [], "message": "Those pages are not in this paper."}
    return {"pages": rendered}


async def search_paper(store: Store, paper_id: str, query: str, top_k: int = 5) -> dict:
    query = query.strip()
    if not query:
        return {"hits": [], "message": "Empty query."}
    top_k = max(1, min(top_k, 10))
    hits = await store.search_chunks(paper_id, query, top_k=top_k)
    return {
        "hits": [
            {"page": hit.page, "score": round(hit.score, 4), "text": hit.text[:800]}
            for hit in hits
        ]
    }


async def web_search(query: str, api_key: str | None) -> dict:
    query = query.strip()
    if not query:
        return {"configured": bool(api_key), "results": [], "message": "Empty query."}
    if not api_key:
        return {"configured": False, "message": UNCONFIGURED_EXA}
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(20.0, connect=8.0)) as client:
            response = await client.post(
                "https://api.exa.ai/search",
                headers={"x-api-key": api_key, "Content-Type": "application/json"},
                json={
                    "query": query,
                    "numResults": 5,
                    "contents": {"highlights": {"maxCharacters": 400}},
                },
            )
    except httpx.HTTPError:
        logger.info("exa search failed host=api.exa.ai")
        return {"configured": True, "message": "Exa could not be reached."}
    if response.status_code >= 400:
        return {"configured": True, "upstream": True, "message": f"Exa returned HTTP {response.status_code}."}
    try:
        payload = response.json()
    except ValueError:
        return {"configured": True, "upstream": True, "message": "Exa returned a response that was not JSON."}
    results = []
    for item in (payload.get("results") or [])[:5]:
        results.append(
            {
                "title": item.get("title"),
                "url": item.get("url"),
                "highlights": item.get("highlights") or [],
            }
        )
    return {"configured": True, "upstream": True, "results": results}


def _x_cache_key(paper_id: str, query: str) -> str:
    digest = hashlib.sha256(query.lower().encode("utf-8")).hexdigest()
    return f"x:{paper_id}:{digest}"


async def x_search(store: Store, paper_id: str, query: str, token: str | None) -> dict:
    query = query.strip()
    if not query:
        return {"configured": bool(token), "tweets": [], "message": "Empty query."}
    if not token:
        return {"configured": False, "message": UNCONFIGURED_X}
    cache_key = _x_cache_key(paper_id, query)
    cached = await store.cache_get(cache_key)
    if cached:
        try:
            payload = json.loads(cached)
        except ValueError:
            payload = None
        if isinstance(payload, dict):
            payload["cached"] = True
            payload["upstream"] = False
            return payload
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(20.0, connect=8.0)) as client:
            response = await client.get(
                "https://api.x.com/2/tweets/search/recent",
                headers={"Authorization": f"Bearer {token}"},
                params={
                    "query": query,
                    "max_results": 10,
                    "tweet.fields": "created_at,public_metrics,author_id",
                },
            )
    except httpx.HTTPError:
        logger.info("x search failed host=api.x.com")
        return {"configured": True, "message": "X could not be reached."}
    if response.status_code >= 400:
        return {"configured": True, "upstream": True, "message": f"X API returned HTTP {response.status_code}."}
    try:
        data = response.json()
    except ValueError:
        return {"configured": True, "upstream": True, "message": "X returned a response that was not JSON."}
    tweets = []
    for tweet in (data.get("data") or [])[:10]:
        tweets.append(
            {
                "id": tweet.get("id"),
                "text": tweet.get("text"),
                "created_at": tweet.get("created_at"),
                "author_id": tweet.get("author_id"),
            }
        )
    payload = {"configured": True, "tweets": tweets, "cached": False, "upstream": True}
    await store.cache_put(cache_key, json.dumps(payload), X_CACHE_TTL_SECONDS)
    return payload
