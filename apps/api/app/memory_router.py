"""View and edit the signed-in user's Markdown memory and personalization flag."""

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app.agent.memory import MEMORY_MAX_CHARS, MemoryConflict, MemoryTooLarge, normalize_memory
from app.factory import Services, get_services

router = APIRouter(prefix="/memory", tags=["memory"])


class MemoryUpdate(BaseModel):
    markdown: str | None = Field(default=None, max_length=MEMORY_MAX_CHARS + 1)
    personalization: bool | None = None
    revision: int | None = None
    restore_previous: bool = False


def _view(record) -> dict[str, object]:
    return {
        "markdown": record.markdown,
        "personalization": record.personalization,
        "updated_at": record.updated_at,
        "revision": record.revision,
        "previous_markdown": record.previous_markdown,
        "max_chars": MEMORY_MAX_CHARS,
    }


@router.get("")
async def read_memory(services: Services = Depends(get_services)) -> dict[str, object]:
    return _view(await services.store.get_memory())


@router.put("")
async def write_memory(
    body: MemoryUpdate,
    services: Services = Depends(get_services),
) -> dict[str, object]:
    markdown = None
    expected = body.revision
    if body.restore_previous:
        current = await services.store.get_memory()
        if not current.previous_markdown and current.revision == 0:
            raise HTTPException(status_code=400, detail="There is no previous memory to restore.")
        markdown = current.previous_markdown
        if expected is None:
            expected = current.revision
    elif body.markdown is not None:
        try:
            markdown = normalize_memory(body.markdown)
        except MemoryTooLarge as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if expected is None:
            raise HTTPException(status_code=400, detail="A memory revision is required to save Markdown.")
    try:
        saved = await services.store.put_memory(
            markdown=markdown,
            personalization=body.personalization,
            expected_revision=expected if markdown is not None else None,
        )
    except MemoryConflict as exc:
        raise HTTPException(
            status_code=409,
            detail={
                "message": "Memory changed since it was loaded. Reload and save again.",
                "memory": _view(exc.current),
            },
        ) from exc
    return _view(saved)
