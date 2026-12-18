"""Split extracted pages into citation-sized chunks."""

from app.models import ChunkDraft, PageText


def chunk_pages(
    pages: list[PageText],
    *,
    target_chars: int = 1400,
    overlap: int = 180,
) -> list[ChunkDraft]:
    if target_chars < 40:
        raise ValueError("target_chars must be at least 40")
    if overlap < 0 or overlap >= target_chars:
        raise ValueError("overlap must be smaller than target_chars")

    chunks: list[ChunkDraft] = []
    index = 0
    for page in pages:
        text = " ".join(page.text.split())
        if not text:
            continue
        start = 0
        length = len(text)
        while start < length:
            end = min(length, start + target_chars)
            if end < length:
                space = text.rfind(" ", start + (target_chars // 2), end)
                if space != -1:
                    end = space
            piece = text[start:end].strip()
            if piece:
                chunks.append(ChunkDraft(page=page.page, chunk_index=index, text=piece))
                index += 1
            if end >= length:
                break
            next_start = end - overlap
            if next_start <= start:
                next_start = end
            start = next_start
    return chunks
