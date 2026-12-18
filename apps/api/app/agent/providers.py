"""Model providers. Gemini is a managed-tier stub until Milestone 3."""


class GeminiManagedProvider:
    """Vertex / Gemini managed tier.

    Local BYOK never selects this unless Settings explicitly set
    ``provider=gemini``. The loop then returns a clear error instead of
    calling a guessed endpoint.
    """

    name = "gemini"

    def configured(self) -> bool:
        return False

    def refuse_message(self) -> str:
        return (
            "The Gemini managed tier is not configured yet. "
            "It ships in Milestone 3. Choose an OpenAI-compatible base URL, API key, and model in Settings."
        )
