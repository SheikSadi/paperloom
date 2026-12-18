"""Page-numbered text and Markdown extraction via PyMuPDF."""

import pymupdf

from app.models import PageText
from app.papers.arxiv import ArxivError

MAX_PDF_PAGES = 500


def extract_pages(data: bytes) -> list[PageText]:
    if not data.startswith(b"%PDF"):
        raise ArxivError("Upload a PDF file.", 400)
    try:
        document = pymupdf.open(stream=data, filetype="pdf")
    except Exception as exc:
        raise ArxivError("Could not read that PDF. It may be encrypted or damaged.", 400) from exc
    try:
        if document.needs_pass:
            raise ArxivError("That PDF is encrypted.", 400)
        if document.page_count > MAX_PDF_PAGES:
            raise ArxivError(f"PDFs are limited to {MAX_PDF_PAGES} pages.", 413)
        pages: list[PageText] = []
        for index, page in enumerate(document, start=1):
            text = _clean(page.get_text("text") or "")
            markdown = _page_markdown(page) or text
            pages.append(PageText(page=index, text=text, markdown=markdown))
        return pages
    finally:
        document.close()


def pdf_title(data: bytes) -> str | None:
    try:
        document = pymupdf.open(stream=data, filetype="pdf")
    except Exception:
        return None
    try:
        title = ((document.metadata or {}).get("title") or "").strip()
        return title or None
    finally:
        document.close()


def _clean(text: str) -> str:
    text = text.replace("\x00", "")
    lines = [line.rstrip() for line in text.splitlines()]
    output: list[str] = []
    blanks = 0
    for line in lines:
        if not line.strip():
            blanks += 1
            if blanks <= 1:
                output.append("")
        else:
            blanks = 0
            output.append(line.strip())
    return "\n".join(output).strip()


def _page_markdown(page: pymupdf.Page) -> str:
    data = page.get_text("dict") or {}
    blocks: list[str] = []
    for block in data.get("blocks", []):
        if block.get("type") != 0:
            continue
        line_texts: list[str] = []
        max_size = 0.0
        for line in block.get("lines", []):
            spans = line.get("spans") or []
            text = "".join(span.get("text", "") for span in spans).strip()
            if not text:
                continue
            size = max((float(span.get("size") or 0) for span in spans), default=0.0)
            max_size = max(max_size, size)
            line_texts.append(text)
        if not line_texts:
            continue
        body = " ".join(line_texts).strip()
        if max_size >= 16:
            blocks.append(f"# {body}")
        elif max_size >= 13.5:
            blocks.append(f"## {body}")
        else:
            blocks.append(body)
    return "\n\n".join(blocks).strip()
