"""Resolve provider and model when a vault row is missing or stale."""

from app.agent.llm import resolve_gemini_model


def default_provider_for(storage: str) -> str:
    """Hosted accounts start on managed Gemini. Local desks stay OpenAI-compatible."""

    return "gemini" if (storage or "").strip().lower() == "gcp" else "openai"


def resolve_provider(saved: str | None, storage: str) -> str:
    candidate = (saved or "").strip().lower()
    if candidate in {"openai", "gemini"}:
        return candidate
    return default_provider_for(storage)


def resolve_model(saved: str | None, *, provider: str, settings: object) -> str:
    if provider == "gemini":
        fallback = str(getattr(settings, "gemini_model", "") or "")
        return resolve_gemini_model(saved or fallback)
    candidate = (saved or "").strip()
    if candidate:
        return candidate
    return str(getattr(settings, "default_model", "") or "gpt-4o-mini")
