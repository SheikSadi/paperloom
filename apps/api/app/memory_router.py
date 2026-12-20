"""View and edit the signed-in user's Markdown memory and personalization flag."""

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app.agent.memory import MEMORY_MAX_CHARS, MemoryTooLarge, normalize_memory
from app.factory import Services, get_services

router = APIRouter(prefix="/memory", tags=["memory"])


class MemoryUpdate(BaseModel):
    markdown: str | None = Field(default=None, max_length=MEMORY_MAX_CHARS + 1)
    personalization: bool | None = None


def _view(record) -> dict[str, object]:
    return {
        "markdown": record.markdown,
        "personalization": record.personalization,
        "updated_at": record.updated_at,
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
    if body.markdown is not None:
        try:
            markdown = normalize_memory(body.markdown)
        except MemoryTooLarge as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    saved = await services.store.put_memory(markdown=markdown, personalization=body.personalization)
    return _view(saved)
