"""HTTP header helpers that stay inside latin-1."""

import re
from urllib.parse import quote

_UNSAFE = re.compile(r"[^A-Za-z0-9._-]+")


def content_disposition(filename: str) -> str:
    """ASCII ``filename`` plus an RFC 5987 ``filename*`` for the original name."""

    cleaned = (filename or "").replace("\r", "").replace("\n", "").replace('"', "").strip()
    if not cleaned:
        cleaned = "paper.pdf"
    ascii_name = _ascii_filename(cleaned)
    encoded = quote(cleaned, safe="")
    return f"inline; filename=\"{ascii_name}\"; filename*=UTF-8''{encoded}"


def _ascii_filename(cleaned: str) -> str:
    """ASCII fallback that keeps a real stem.

    ``গবেষণা.pdf`` has no ASCII stem. Stripping the non-ASCII characters would
    leave the extension and produce ``pdf.pdf``. Use ``paper.pdf`` instead.
    The RFC 5987 ``filename*`` parameter still carries the original UTF-8 name.
    """

    replaced = _UNSAFE.sub("_", cleaned)
    suffix = ".pdf" if replaced.lower().endswith(".pdf") else ""
    stem = replaced[: -len(suffix)] if suffix else replaced
    stem = stem.strip("._")
    if not stem or not re.search(r"[A-Za-z0-9]", stem):
        return "paper.pdf"
    if suffix:
        return f"{stem}{suffix}"
    return f"{stem}.pdf"
