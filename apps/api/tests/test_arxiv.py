import pytest

from app.papers.arxiv import (
    MAX_PDF_BYTES,
    ArxivError,
    check_pdf_size,
    normalize_arxiv_id,
    parse_atom,
    read_limited,
)


@pytest.mark.parametrize(
    ("raw", "base", "version"),
    [
        ("2301.07041", "2301.07041", None),
        ("  2301.07041v3  ", "2301.07041", "v3"),
        ("arxiv:2301.07041", "2301.07041", None),
        ("https://arxiv.org/abs/2301.07041", "2301.07041", None),
        ("https://arxiv.org/pdf/2301.07041.pdf", "2301.07041", None),
        ("https://arxiv.org/pdf/2301.07041v2", "2301.07041", "v2"),
        ("https://export.arxiv.org/abs/2301.07041", "2301.07041", None),
        ("https://alphaxiv.org/abs/2301.07041", "2301.07041", None),
        ("https://www.alphaxiv.org/overview/2301.07041", "2301.07041", None),
        ("https://alphaxiv.org/html/2401.00001v1", "2401.00001", "v1"),
        ("hep-th/9901001", "hep-th/9901001", None),
        ("https://arxiv.org/abs/hep-th/9901001v2", "hep-th/9901001", "v2"),
        ("https://arxiv.org/pdf/math.GT/0309136.pdf", "math.GT/0309136", None),
        ("https://arxiv.org/abs/cs.CV/0701001v1", "cs.CV/0701001", "v1"),
    ],
)
def test_normalize_arxiv_id(raw: str, base: str, version: str | None) -> None:
    parsed = normalize_arxiv_id(raw)
    assert parsed.base == base
    assert parsed.version == version
    assert parsed.canonical == base + (version or "")


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "   ",
        "not a paper",
        "https://example.com/abs/2301.07041",
        "ftp://arxiv.org/pdf/2301.07041.pdf",
        "https://arxiv.org/abs/",
    ],
)
def test_normalize_rejects_junk(raw: str) -> None:
    with pytest.raises(ArxivError):
        normalize_arxiv_id(raw)


def test_pdf_size_limit() -> None:
    check_pdf_size(MAX_PDF_BYTES)
    with pytest.raises(ArxivError) as caught:
        check_pdf_size(MAX_PDF_BYTES + 1)
    assert caught.value.status_code == 413
    with pytest.raises(ArxivError):
        read_limited([b"a" * 10, b"b" * 10], limit=15)


ATOM = """<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom">
  <entry>
    <id>http://arxiv.org/abs/1706.03762v7</id>
    <title>Attention Is All You Need</title>
    <summary>We propose a new network architecture, the Transformer.</summary>
    <published>2017-06-12T00:00:00Z</published>
    <author><name>Ashish Vaswani</name></author>
    <author><name>Noam Shazeer</name></author>
  </entry>
  <entry>
    <id>http://arxiv.org/api/errors#missing</id>
    <title>Error</title>
    <summary>id not found</summary>
  </entry>
</feed>
"""


def test_parse_atom_skips_errors_and_strips_version() -> None:
    entries = parse_atom(ATOM)
    assert len(entries) == 1
    assert entries[0].arxiv_id == "1706.03762"
    assert entries[0].title == "Attention Is All You Need"
    assert entries[0].authors == ["Ashish Vaswani", "Noam Shazeer"]
    assert "Transformer" in entries[0].summary
