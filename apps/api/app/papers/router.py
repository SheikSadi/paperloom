"""Paper ingest, library, and PDF bytes."""

import re

from fastapi import APIRouter, Depends, HTTPException, Query, Response, UploadFile
from pydantic import BaseModel, Field

from app.agent.react import public_tool_trace
from app.factory import Services, get_services
from app.papers.arxiv import ArxivError, search_arxiv
from app.papers.headers import content_disposition
from app.papers.service import ingest_arxiv, ingest_upload

MAX_PAGE_SPAN = 8

router = APIRouter(tags=["papers"])

_PAPER_ID = re.compile(r"^p_[a-f0-9]{16}$")
_THREAD_ID = re.compile(r"^t_[a-f0-9]{16}$")


class IngestArxiv(BaseModel):
    identifier: str = Field(min_length=1, max_length=500)


class PaperOut(BaseModel):
    id: str
    source: str
    title: str
    authors: list[str]
    abstract: str
    arxiv_id: str | None
    published: str | None
    page_count: int
    filename: str | None
    created_at: str
    updated_at: str


class ArxivHitOut(BaseModel):
    arxiv_id: str
    title: str
    authors: list[str]
    summary: str
    published: str | None


def paper_out(paper) -> PaperOut:
    return PaperOut(
        id=paper.id,
        source=paper.source,
        title=paper.title,
        authors=paper.authors,
        abstract=paper.abstract,
        arxiv_id=paper.arxiv_id,
        published=paper.published,
        page_count=paper.page_count,
        filename=paper.filename,
        created_at=paper.created_at,
        updated_at=paper.updated_at,
    )


def _require_paper_id(paper_id: str) -> str:
    if not _PAPER_ID.fullmatch(paper_id):
        raise HTTPException(status_code=404, detail="Paper not found.")
    return paper_id


@router.get("/papers")
async def list_papers(
    limit: int = Query(default=30, ge=1, le=100),
    services: Services = Depends(get_services),
) -> dict[str, list[PaperOut]]:
    papers = await services.store.list_papers(limit=limit)
    return {"papers": [paper_out(paper) for paper in papers]}


@router.post("/papers", response_model=PaperOut)
async def open_arxiv(
    body: IngestArxiv,
    services: Services = Depends(get_services),
) -> PaperOut:
    paper = await ingest_arxiv(services, body.identifier)
    return paper_out(paper)


@router.post("/papers/upload", response_model=PaperOut)
async def upload_pdf(
    file: UploadFile,
    services: Services = Depends(get_services),
) -> PaperOut:
    data = await file.read(50 * 1024 * 1024 + 1)
    paper = await ingest_upload(services, file.filename or "upload.pdf", data)
    return paper_out(paper)


@router.get("/papers/{paper_id}", response_model=PaperOut)
async def get_paper(paper_id: str, services: Services = Depends(get_services)) -> PaperOut:
    _require_paper_id(paper_id)
    paper = await services.store.get_paper(paper_id)
    if paper is None:
        raise HTTPException(status_code=404, detail="Paper not found.")
    return paper_out(paper)


@router.get("/papers/{paper_id}/pdf")
async def get_pdf(paper_id: str, services: Services = Depends(get_services)) -> Response:
    _require_paper_id(paper_id)
    paper = await services.store.get_paper(paper_id)
    if paper is None:
        raise HTTPException(status_code=404, detail="Paper not found.")
    data = await services.blobs.get_pdf(paper_id)
    if data is None:
        raise HTTPException(status_code=404, detail="PDF is not in the local cache.")
    filename = paper.filename or f"{paper_id}.pdf"
    return Response(
        content=data,
        media_type="application/pdf",
        headers={"Content-Disposition": content_disposition(filename)},
    )


@router.get("/papers/{paper_id}/pages")
async def get_pages(
    paper_id: str,
    start: int = Query(default=1, ge=1),
    end: int = Query(default=1, ge=1),
    services: Services = Depends(get_services),
) -> dict[str, list[dict[str, object]]]:
    _require_paper_id(paper_id)
    paper = await services.store.get_paper(paper_id)
    if paper is None:
        raise HTTPException(status_code=404, detail="Paper not found.")
    if end < start:
        start, end = end, start
    if end - start + 1 > MAX_PAGE_SPAN:
        raise HTTPException(
            status_code=400,
            detail=f"Page spans are limited to {MAX_PAGE_SPAN} pages.",
        )
    pages = await services.store.get_pages(paper_id, start, end)
    return {
        "pages": [
            {"page": page.page, "text": page.text, "markdown": page.markdown} for page in pages
        ]
    }


@router.get("/papers/{paper_id}/threads")
async def list_threads(paper_id: str, services: Services = Depends(get_services)) -> dict:
    _require_paper_id(paper_id)
    paper = await services.store.get_paper(paper_id)
    if paper is None:
        raise HTTPException(status_code=404, detail="Paper not found.")
    threads = await services.store.list_threads(paper_id)
    return {
        "threads": [
            {
                "id": thread.id,
                "paper_id": thread.paper_id,
                "title": thread.title,
                "created_at": thread.created_at,
            }
            for thread in threads
        ]
    }


@router.get("/threads/{thread_id}")
async def get_thread(thread_id: str, services: Services = Depends(get_services)) -> dict:
    if not _THREAD_ID.fullmatch(thread_id):
        raise HTTPException(status_code=404, detail="Thread not found.")
    thread = await services.store.get_thread(thread_id)
    if thread is None:
        raise HTTPException(status_code=404, detail="Thread not found.")
    messages = await services.store.list_messages(thread_id)
    return {
        "thread": {
            "id": thread.id,
            "paper_id": thread.paper_id,
            "title": thread.title,
            "created_at": thread.created_at,
        },
        "messages": [
            {
                "id": message.id,
                "role": message.role,
                "content": message.content,
                "citations": message.citations,
                "tool_trace": public_tool_trace(message.tool_trace),
                "created_at": message.created_at,
            }
            for message in messages
        ],
    }


@router.get("/arxiv/search")
async def arxiv_search(
    q: str = Query(default="", max_length=300),
    max_results: int = Query(default=8, ge=1, le=15),
) -> dict[str, list[ArxivHitOut]]:
    if not q.strip():
        return {"results": []}
    hits = await search_arxiv(q, max_results=max_results)
    return {
        "results": [
            ArxivHitOut(
                arxiv_id=hit.arxiv_id,
                title=hit.title,
                authors=hit.authors,
                summary=hit.summary,
                published=hit.published,
            )
            for hit in hits
        ]
    }

