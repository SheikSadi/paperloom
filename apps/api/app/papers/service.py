"""Persist an arXiv download or an uploaded PDF."""

import asyncio
from pathlib import Path
from uuid import uuid4

from app.adapters.base import IngestLeaseLost
from app.clock import utcnow_iso
from app.factory import Services
from app.models import ChunkRecord, PageRecord, PaperRecord
from app.security.identity import lease_owner
from app.papers.arxiv import (
    MAX_PDF_BYTES,
    ArxivError,
    arxiv_client,
    check_pdf_size,
    fetch_metadata,
    fetch_pdf,
    normalize_arxiv_id,
)
from app.papers.chunking import chunk_pages
from app.papers.pdf import extract_pages, pdf_title


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid4().hex[:16]}"


async def ingest_arxiv(services: Services, identifier: str) -> PaperRecord:
    arxiv_id = normalize_arxiv_id(identifier)
    acquire = getattr(services.store, "acquire_arxiv_lease", None)
    if acquire is None:
        async with arxiv_client() as client:
            metadata = await fetch_metadata(client, arxiv_id)
            pdf = await fetch_pdf(client, arxiv_id)
        return await persist_pdf(
            services,
            source="arxiv",
            data=pdf,
            title=metadata.title,
            authors=metadata.authors,
            abstract=metadata.summary,
            arxiv_id=arxiv_id.base,
            published=metadata.published,
            filename=f"{arxiv_id.canonical}.pdf",
        )
    return await _ingest_arxiv_once(services, arxiv_id)


async def _ingest_arxiv_once(services: Services, arxiv_id) -> PaperRecord:
    """One shared parse per arXiv id. The Firestore lease blocks a second writer."""

    owner = new_id("l")
    paper_id = ""
    acquired = False
    for _ in range(30):
        lease = await services.store.acquire_arxiv_lease(arxiv_id.base, owner, ttl_seconds=180)
        paper_id = lease["paper_id"]
        if lease["state"] == "ready":
            paper = await services.store.get_paper(paper_id)
            if paper is not None:
                remember = getattr(services.store, "remember_paper", None)
                if remember is not None:
                    await remember(paper)
                return paper
        if lease["state"] == "acquired":
            acquired = True
            break
        await asyncio.sleep(0.25)
    if not acquired:
        raise ArxivError("This paper is already being prepared. Try again in a moment.", 409)
    token = lease_owner.set(owner)
    try:
        async with arxiv_client() as client:
            metadata = await fetch_metadata(client, arxiv_id)
            pdf = await fetch_pdf(client, arxiv_id)
        return await persist_pdf(
            services,
            source="arxiv",
            data=pdf,
            title=metadata.title,
            authors=metadata.authors,
            abstract=metadata.summary,
            arxiv_id=arxiv_id.base,
            published=metadata.published,
            filename=f"{arxiv_id.canonical}.pdf",
        )
    except IngestLeaseLost as exc:
        raise ArxivError("This paper is already being prepared. Try again in a moment.", 409) from exc
    except Exception:
        release = getattr(services.store, "release_arxiv_lease", None)
        if release is not None and paper_id:
            await release(paper_id, owner)
        raise
    finally:
        lease_owner.reset(token)


async def ingest_upload(services: Services, filename: str, data: bytes) -> PaperRecord:
    check_pdf_size(len(data))
    if not data.startswith(b"%PDF"):
        raise ArxivError("Upload a PDF file.", 400)
    safe_name = Path(filename or "upload.pdf").name
    title = await asyncio.to_thread(pdf_title, data) or Path(safe_name).stem or "Untitled PDF"
    return await persist_pdf(
        services,
        source="upload",
        data=data,
        title=title,
        authors=[],
        abstract="",
        arxiv_id=None,
        published=None,
        filename=safe_name,
    )


async def persist_pdf(
    services: Services,
    *,
    source: str,
    data: bytes,
    title: str,
    authors: list[str],
    abstract: str,
    arxiv_id: str | None,
    published: str | None,
    filename: str | None,
) -> PaperRecord:
    if len(data) > MAX_PDF_BYTES:
        raise ArxivError("That PDF is larger than the 50 MB limit.", 413)
    pages = await asyncio.to_thread(extract_pages, data)
    drafts = await asyncio.to_thread(chunk_pages, pages)
    existing = await services.store.get_paper_by_arxiv(arxiv_id) if arxiv_id else None
    now = utcnow_iso()
    paper = PaperRecord(
        id=existing.id if existing else new_id("p"),
        source=source,
        title=title.strip() or "Untitled PDF",
        authors=authors,
        abstract=abstract,
        arxiv_id=arxiv_id,
        published=published,
        page_count=len(pages),
        created_at=existing.created_at if existing else now,
        updated_at=now,
        filename=filename,
    )
    page_records = [
        PageRecord(paper_id=paper.id, page=page.page, text=page.text, markdown=page.markdown)
        for page in pages
    ]
    chunk_records = [
        ChunkRecord(
            id=new_id("c"),
            paper_id=paper.id,
            page=draft.page,
            chunk_index=draft.chunk_index,
            text=draft.text,
        )
        for draft in drafts
    ]
    await services.blobs.put_pdf(paper.id, data)
    try:
        await services.store.save_ingested_paper(paper, page_records, chunk_records)
    except Exception:
        if existing is None:
            await services.blobs.delete_pdf(paper.id)
        raise
    put_markdown = getattr(services.blobs, "put_markdown", None)
    if put_markdown is not None:
        markdown = "\n\n".join(page.markdown for page in pages if page.markdown.strip())
        await put_markdown(paper.id, markdown)
    return paper
