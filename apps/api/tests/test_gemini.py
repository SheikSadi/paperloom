"""Managed Gemini: model selection and exact token usage."""

from types import SimpleNamespace

import pytest

from app.adapters.local import LocalDatabase, LocalStore
from app.agent.llm import (
    GeminiResult,
    ManagedGeminiClient,
    ManagedGeminiProvider,
    TokenUsage,
    managed_gemini_client,
    resolve_gemini_model,
    smoke_managed_gemini,
    vertex_location_of,
)
from app.agent.react import iter_react_events
from app.config import Settings
from app.models import ChunkRecord, PageRecord, PaperRecord


def test_only_flash_and_pro_are_selectable() -> None:
    assert resolve_gemini_model(None) == "gemini-3.8-flash"
    assert resolve_gemini_model("gemini-3.8-flash") == "gemini-3.8-flash"
    assert resolve_gemini_model("gemini-4-hydrogen") == "gemini-4-hydrogen"
    assert resolve_gemini_model("gpt-4o-mini") == "gemini-3.8-flash"
    assert resolve_gemini_model("gemini-2.0-flash") == "gemini-3.8-flash"


def test_legacy_gemini_settings_map_to_current_models() -> None:
    assert resolve_gemini_model("gemini-2.5-flash") == "gemini-3.8-flash"
    assert resolve_gemini_model("gemini-3-flash-preview") == "gemini-3.8-flash"
    assert resolve_gemini_model("gemini-2.5-pro") == "gemini-4-hydrogen"
    assert resolve_gemini_model("gemini-3.1-pro-preview") == "gemini-4-hydrogen"


def test_vertex_location_defaults_to_global_and_ignores_cloud_run_region() -> None:
    settings = Settings(storage="gcp", gcp_project="sheiksadi-dev", gcp_region="us-central1")
    assert settings.gcp_region == "us-central1"
    assert settings.vertex_location == "global"
    assert vertex_location_of(settings) == "global"
    client = managed_gemini_client(settings, "gemini-2.5-flash")
    assert client.provider.location == "global"
    assert client.model == "gemini-3.8-flash"


def test_sdk_import_is_lazy() -> None:
    provider = ManagedGeminiProvider(
        project="sheiksadi-dev",
        location="global",
        model="gemini-4-hydrogen",
    )
    assert provider.model == "gemini-4-hydrogen"
    with pytest.raises(ImportError):
        provider._sdk()


class _Models:
    def __init__(self, responses: list) -> None:
        self._responses = list(responses)
        self.calls: list[dict] = []

    async def generate_content(self, *, model, contents, config=None):
        self.calls.append({"model": model, "contents": contents, "config": config})
        return self._responses.pop(0)


@pytest.mark.asyncio
async def test_generate_reports_the_sdk_token_counts() -> None:
    models = _Models(
        [
            SimpleNamespace(
                text="p",
                function_calls=[],
                usage_metadata=SimpleNamespace(prompt_token_count=9, candidates_token_count=1),
            )
        ]
    )
    provider = ManagedGeminiProvider(
        project="sheiksadi-dev",
        location="global",
        model="not-a-gemini",
        client=SimpleNamespace(aio=SimpleNamespace(models=models)),
    )
    result = await provider.generate([{"role": "user", "content": "Reply with p."}])
    assert provider.model == "gemini-3.8-flash"
    assert models.calls[0]["model"] == "gemini-3.8-flash"
    assert models.calls[0]["config"]["max_output_tokens"] == 4096
    assert result.usage == TokenUsage(input_tokens=9, output_tokens=1)
    assert result.text == "p"


@pytest.mark.asyncio
async def test_react_loop_sums_gemini_usage(tmp_path) -> None:
    database = LocalDatabase(tmp_path / "paperloom.db")
    await database.connect()
    store = LocalStore(database)
    paper = PaperRecord(
        id="p_geminipaper00001",
        source="upload",
        title="Attention",
        authors=["Vaswani"],
        abstract="Transformers.",
        arxiv_id=None,
        published=None,
        page_count=1,
        created_at="2026-01-01T00:00:00+00:00",
        updated_at="2026-01-01T00:00:00+00:00",
    )
    await store.save_ingested_paper(
        paper,
        [PageRecord(paper.id, 1, "Self-attention replaces recurrence.", "# Attention")],
        [ChunkRecord("c_geminichunk0001", paper.id, 1, 0, "Self-attention replaces recurrence.")],
    )
    models = _Models(
        [
            SimpleNamespace(
                text="",
                function_calls=[
                    SimpleNamespace(name="search_paper", args={"query": "attention", "top_k": 3})
                ],
                usage_metadata=SimpleNamespace(prompt_token_count=11, candidates_token_count=4),
            ),
            SimpleNamespace(
                text="Self-attention replaces recurrence [p. 1].",
                function_calls=[],
                usage_metadata=SimpleNamespace(prompt_token_count=20, candidates_token_count=8),
            ),
        ]
    )
    shim = ManagedGeminiClient(
        ManagedGeminiProvider(
            project="sheiksadi-dev",
            location="global",
            model="gemini-4-hydrogen",
            client=SimpleNamespace(aio=SimpleNamespace(models=models)),
        )
    )
    try:
        events = [
            event
            async for event in iter_react_events(
                store=store,
                paper=paper,
                history=[],
                user_message="What replaces recurrence?",
                client=shim,
                model=shim.model,
                provider="gemini",
                exa_key=None,
                x_token=None,
            )
        ]
    finally:
        await database.close()
    names = [name for name, _data in events]
    assert "tool_result" in names
    assert names[-1] == "citations"
    usages = [data for name, data in events if name == "usage"]
    assert sum(item["input_tokens"] for item in usages) == 31
    assert sum(item["output_tokens"] for item in usages) == 12
    assert len(usages) == 2
    assert models.calls[0]["model"] == "gemini-4-hydrogen"


@pytest.mark.asyncio
async def test_smoke_reports_usage_without_the_reply(monkeypatch: pytest.MonkeyPatch) -> None:
    closed = {"value": False}

    class Closable:
        async def aclose(self) -> None:
            closed["value"] = True

    async def fake_generate(self, messages, tools=None):
        assert self.max_output_tokens == 16
        self._client = Closable()
        return GeminiResult(text="p sk-supersecretvalue1234", tool_calls=[], usage=TokenUsage(3, 1))

    monkeypatch.setattr(ManagedGeminiProvider, "generate", fake_generate)
    result = await smoke_managed_gemini(
        Settings(storage="gcp", gcp_project="sheiksadi-dev", gcp_region="us-central1", vertex_location="global"),
        "gemini-4-hydrogen",
    )
    assert result.ok is True
    assert result.method == "gemini"
    assert "3 in / 1 out" in result.detail
    assert "sk-" not in result.detail
    assert closed["value"] is True
