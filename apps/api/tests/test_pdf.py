import pymupdf
import pytest

from app.papers.arxiv import ArxivError
from app.papers.chunking import chunk_pages
from app.papers.pdf import MAX_PDF_PAGES, extract_pages


def _sample_pdf() -> bytes:
    document = pymupdf.open()
    first = document.new_page()
    first.insert_text((72, 80), "Attention Is All You Need", fontsize=18)
    first.insert_text(
        (72, 120),
        "Transformers replace recurrence with self-attention.",
        fontsize=11,
    )
    second = document.new_page()
    second.insert_text((72, 80), "Decoder Stack", fontsize=14)
    second.insert_text(
        (72, 120),
        "The decoder uses masked self-attention over earlier positions.",
        fontsize=11,
    )
    data = document.tobytes()
    document.close()
    return data


def test_extracts_page_text_and_markdown_headings() -> None:
    pages = extract_pages(_sample_pdf())
    assert [page.page for page in pages] == [1, 2]
    assert "self-attention" in pages[0].text
    assert "masked self-attention" in pages[1].text
    assert pages[0].markdown.splitlines()[0].startswith("# Attention Is All You Need")
    assert pages[1].markdown.splitlines()[0].startswith("## Decoder Stack")


def test_rejects_pdfs_over_the_page_cap() -> None:
    document = pymupdf.open()
    for _ in range(MAX_PDF_PAGES + 1):
        document.new_page()
    data = document.tobytes()
    document.close()
    with pytest.raises(ArxivError) as caught:
        extract_pages(data)
    assert caught.value.status_code == 413


def test_chunks_keep_page_citations_and_cover_the_page() -> None:
    pages = extract_pages(_sample_pdf())
    chunks = chunk_pages(pages, target_chars=80, overlap=10)
    assert chunks
    assert all(chunk.page in {1, 2} for chunk in chunks)
    page_one = " ".join(chunk.text for chunk in chunks if chunk.page == 1)
    assert "self-attention" in page_one
    page_two = " ".join(chunk.text for chunk in chunks if chunk.page == 2)
    assert "masked" in page_two
    assert chunks[0].chunk_index == 0
    assert chunks[-1].chunk_index == len(chunks) - 1
