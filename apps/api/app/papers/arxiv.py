"""arXiv identifiers, Atom metadata, and PDF download.

Fetches only ``export.arxiv.org``. User-supplied hosts are not followed.
"""

import re
from urllib.parse import urlparse
from xml.etree import ElementTree as ET

import httpx

from app.models import ArxivId, ArxivMetadata

USER_AGENT = "PaperLoom/0.1 (+https://research.ai4pbd.com; research paper reader)"
MAX_PDF_BYTES = 50 * 1024 * 1024
ATOM = "http://www.w3.org/2005/Atom"

_NEW_ID = re.compile(r"^\d{4}\.\d{4,5}$")
_OLD_ID = re.compile(r"^[a-z-]+(?:\.[A-Za-z-]+)?/\d{7}$")
_VERSIONED = re.compile(r"^(?P<body>.+?)(?P<version>v\d+)$")
_ALLOWED_HOSTS = {"arxiv.org", "export.arxiv.org", "alphaxiv.org"}
_PATH_PREFIXES = {"abs", "pdf", "html", "overview", "src", "format"}


class ArxivError(Exception):
    def __init__(self, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.status_code = status_code


def check_pdf_size(nbytes: int) -> None:
    if nbytes > MAX_PDF_BYTES:
        raise ArxivError("That PDF is larger than the 50 MB limit.", 413)


def read_limited(chunks: list[bytes], limit: int = MAX_PDF_BYTES) -> bytes:
    buffer = bytearray()
    for chunk in chunks:
        buffer.extend(chunk)
        if len(buffer) > limit:
            raise ArxivError("That PDF is larger than the 50 MB limit.", 413)
    return bytes(buffer)


def normalize_arxiv_id(value: str) -> ArxivId:
    """Accept a bare id or an arXiv / alphaXiv URL, including a version suffix."""

    raw = (value or "").strip()
    if not raw:
        raise ArxivError("Enter an arXiv id or URL.")

    candidate = raw
    lowered = raw.lower()
    looks_like_url = (
        "://" in raw
        or lowered.startswith("arxiv.org")
        or lowered.startswith("www.arxiv.org")
        or "alphaxiv.org" in lowered
        or lowered.startswith("arxiv:")
    )
    if looks_like_url:
        candidate = _id_from_url(raw)

    candidate = candidate.strip().strip("/")
    candidate = re.sub(r"(?i)^arxiv:", "", candidate).strip()
    if candidate.lower().endswith(".pdf"):
        candidate = candidate[: -len(".pdf")]

    version: str | None = None
    matched = _VERSIONED.match(candidate)
    if matched and (_NEW_ID.match(matched.group("body")) or _OLD_ID.match(matched.group("body"))):
        version = matched.group("version")
        candidate = matched.group("body")

    if _NEW_ID.match(candidate) or _OLD_ID.match(candidate):
        return ArxivId(base=candidate, version=version)
    raise ArxivError(f"Could not parse an arXiv id from '{raw}'.")


def _id_from_url(raw: str) -> str:
    text = raw.strip()
    if text.lower().startswith("arxiv:"):
        return text.split(":", 1)[1].strip()
    if "://" not in text:
        text = "https://" + text
    parsed = urlparse(text)
    scheme = (parsed.scheme or "").lower()
    if scheme not in {"http", "https"}:
        raise ArxivError("Only http(s) arXiv links are accepted.")
    host = (parsed.hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]
    if host not in _ALLOWED_HOSTS and not host.endswith(".arxiv.org"):
        raise ArxivError("Only arxiv.org and alphaxiv.org links are accepted.")
    parts = [part for part in parsed.path.split("/") if part]
    if not parts:
        raise ArxivError("That URL does not contain an arXiv id.")
    if parts[0] in _PATH_PREFIXES:
        parts = parts[1:]
    if not parts:
        raise ArxivError("That URL does not contain an arXiv id.")
    last = parts[-1]
    if last.lower().endswith(".pdf"):
        last = last[: -len(".pdf")]
        parts = [*parts[:-1], last]
    if (
        len(parts) >= 2
        and re.fullmatch(r"\d{7}(v\d+)?", parts[-1])
        and not re.fullmatch(r"\d{4}\.\d{4,5}(v\d+)?", parts[-1])
    ):
        return f"{parts[-2]}/{parts[-1]}"
    return parts[-1]


def _collapse(text: str | None) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


def parse_atom(xml_text: str) -> list[ArxivMetadata]:
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError as exc:
        raise ArxivError("arXiv returned metadata that could not be read.", 502) from exc
    ns = {"a": ATOM}
    found: list[ArxivMetadata] = []
    for entry in root.findall("a:entry", ns):
        title = _collapse(entry.findtext("a:title", default="", namespaces=ns))
        summary = _collapse(entry.findtext("a:summary", default="", namespaces=ns))
        entry_id = _collapse(entry.findtext("a:id", default="", namespaces=ns))
        if title.lower() == "error" or "api/errors" in entry_id or not entry_id:
            continue
        authors = [
            _collapse(node.text)
            for node in entry.findall("a:author/a:name", ns)
            if node.text and _collapse(node.text)
        ]
        published = _collapse(entry.findtext("a:published", default="", namespaces=ns)) or None
        arxiv_id = entry_id.rsplit("/abs/", 1)[-1] if "/abs/" in entry_id else entry_id
        arxiv_id = re.sub(r"v\d+$", "", arxiv_id)
        found.append(
            ArxivMetadata(
                arxiv_id=arxiv_id,
                title=title or "Untitled",
                authors=authors,
                summary=summary,
                published=published,
            )
        )
    return found


def arxiv_client() -> httpx.AsyncClient:
    return httpx.AsyncClient(
        timeout=httpx.Timeout(60.0, connect=15.0),
        headers={"User-Agent": USER_AGENT, "Accept": "application/pdf, application/atom+xml, */*"},
        follow_redirects=True,
    )


async def fetch_metadata(client: httpx.AsyncClient, arxiv_id: ArxivId) -> ArxivMetadata:
    try:
        response = await client.get(
            "https://export.arxiv.org/api/query",
            params={"id_list": arxiv_id.base},
        )
    except httpx.HTTPError as exc:
        raise ArxivError("arXiv could not be reached.", 502) from exc
    if response.status_code >= 400:
        raise ArxivError(f"arXiv metadata request failed ({response.status_code}).", 502)
    entries = parse_atom(response.text)
    if not entries:
        raise ArxivError("No paper found for that arXiv id.", 404)
    return entries[0]


async def fetch_pdf(client: httpx.AsyncClient, arxiv_id: ArxivId) -> bytes:
    url = f"https://export.arxiv.org/pdf/{arxiv_id.canonical}.pdf"
    try:
        return await _read_pdf(client, url)
    except httpx.HTTPError as exc:
        raise ArxivError("arXiv could not be reached.", 502) from exc


async def _read_pdf(client: httpx.AsyncClient, url: str) -> bytes:
    async with client.stream("GET", url) as response:
        if response.status_code == 404:
            raise ArxivError("arXiv has no PDF for that id.", 404)
        if response.status_code >= 400:
            raise ArxivError(f"arXiv PDF request failed ({response.status_code}).", 502)
        announced = response.headers.get("content-length")
        if announced and announced.isdigit():
            check_pdf_size(int(announced))
        buffer = bytearray()
        async for chunk in response.aiter_bytes(chunk_size=64 * 1024):
            buffer.extend(chunk)
            if len(buffer) > MAX_PDF_BYTES:
                raise ArxivError("That PDF is larger than the 50 MB limit.", 413)
    if not bytes(buffer).startswith(b"%PDF"):
        raise ArxivError("arXiv did not return a PDF.", 502)
    return bytes(buffer)


async def search_arxiv(query: str, max_results: int = 8) -> list[ArxivMetadata]:
    text = query.strip()
    if not text:
        return []
    params: dict[str, str | int]
    try:
        arxiv_id = normalize_arxiv_id(text)
    except ArxivError:
        arxiv_id = None
    if arxiv_id is not None and " " not in text:
        params = {"id_list": arxiv_id.base}
    else:
        params = {"search_query": f"all:{text}", "start": 0, "max_results": max_results}
    try:
        async with arxiv_client() as client:
            response = await client.get("https://export.arxiv.org/api/query", params=params)
    except httpx.HTTPError as exc:
        raise ArxivError("arXiv could not be reached.", 502) from exc
    if response.status_code >= 400:
        raise ArxivError(f"arXiv search failed ({response.status_code}).", 502)
    return parse_atom(response.text)[:max_results]
