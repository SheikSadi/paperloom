"""HTTP header helpers that stay inside latin-1."""

import re
from urllib.parse import quote

_UNSAFE = re.compile(r"[^A-Za-z0-9._-]+")


def content_disposition(filename: str) -> str:
    """ASCII ``filename`` plus an RFC 5987 ``filename*`` for the original name."""

    cleaned = (filename or "").replace("\r", "").replace("\n", "").replace('"', "").strip()
    if not cleaned:
        cleaned = "paper.pdf"
    ascii_name = _UNSAFE.sub("_", cleaned).strip("._") or "paper"
    if not ascii_name.lower().endswith(".pdf"):
        ascii_name = f"{ascii_name}.pdf"
    encoded = quote(cleaned, safe="")
    return f"inline; filename=\"{ascii_name}\"; filename*=UTF-8''{encoded}"
