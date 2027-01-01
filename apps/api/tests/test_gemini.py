"""Managed Gemini: model selection and exact token usage."""

import logging
import sys
from types import SimpleNamespace

import pytest

from app.adapters.local import LocalDatabase, LocalStore
from app.agent.llm import (
    GeminiResult,
    ManagedGeminiClient,
    ManagedGeminiProvider,
    TokenUsage,
    ToolCall,
    _calls_of,
    _to_gemini_contents,
    managed_gemini_client,
    resolve_gemini_model,
    smoke_managed_gemini,
    vertex_location_of,
)
from app.agent.react import STEP_LIMIT_PAUSE, encode_signature, iter_react_events
from app.models import MessageRecord
from app.config import Settings
from app.models import ChunkRecord, PageRecord, PaperRecord
from app.security.redact import install_redaction


@pytest.mark.asyncio
async def test_final_step_keeps_gemini_declarations_and_disables_calling() -> None:
    models = _Models(
        [
            SimpleNamespace(
                text="Answer now.",
                function_calls=[],
                usage_metadata=SimpleNamespace(prompt_token_count=4, candidates_token_count=2),
            )
        ]
    )
    provider = ManagedGeminiProvider(
        project="sheiksadi-dev",
        location="global",
        model="gemini-3.8-flash",
        client=SimpleNamespace(aio=SimpleNamespace(models=models)),
    )
    client = ManagedGeminiClient(provider)
    tools = [{"type": "function", "function": {"name": "search_paper", "parameters": {"type": "object"}}}]
    stream = await client.chat.completions.create(
        model=provider.model,
        messages=[{"role": "user", "content": "Answer now."}],
        tools=tools,
        tool_choice="none",
        stream=True,
    )
    async for _chunk in stream:
        pass
    config = models.calls[0]["config"]
    assert config["tools"][0]["function_declarations"][0]["name"] == "search_paper"
    assert config["tool_config"] == {"function_calling_config": {"mode": "NONE"}}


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
    assert "thinking_config" not in models.calls[0]["config"]
    assert result.usage == TokenUsage(input_tokens=9, output_tokens=1)
    assert result.text == "p"


@pytest.mark.asyncio
async def test_suggestion_generate_uses_low_thinking_and_json() -> None:
    models = _Models(
        [
            SimpleNamespace(
                text='{"questions":["What should I read next?"]}',
                function_calls=[],
                usage_metadata=SimpleNamespace(prompt_token_count=9, candidates_token_count=20),
            )
        ]
    )
    provider = ManagedGeminiProvider(
        project="sheiksadi-dev",
        location="global",
        model="gemini-3.8-flash",
        client=SimpleNamespace(aio=SimpleNamespace(models=models)),
        max_output_tokens=2048,
        thinking_level="LOW",
        response_mime_type="application/json",
    )
    await provider.generate([{"role": "user", "content": "Suggest questions."}])
    config = models.calls[0]["config"]
    assert config["max_output_tokens"] == 2048
    assert config["thinking_config"] == {"thinking_level": "LOW"}
    assert config["response_mime_type"] == "application/json"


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


def _usage(prompt: int = 3, output: int = 2) -> SimpleNamespace:
    return SimpleNamespace(prompt_token_count=prompt, candidates_token_count=output)


def _function_part(name: str, args: dict, signature: bytes | None = None, call_id: str | None = None) -> SimpleNamespace:
    return SimpleNamespace(
        function_call=SimpleNamespace(name=name, args=args, id=call_id),
        functionCall=None,
        thought=False,
        text=None,
        thought_signature=signature,
    )


def _thought_part(text: str, signature: bytes | None = None) -> SimpleNamespace:
    return SimpleNamespace(
        thought=True,
        text=text,
        thought_signature=signature,
        function_call=None,
        functionCall=None,
    )


def _gemini_response(*, text: str = "", parts: list | None = None, function_calls: list | None = None) -> SimpleNamespace:
    candidates = []
    if parts is not None:
        candidates = [SimpleNamespace(content=SimpleNamespace(parts=parts))]
    return SimpleNamespace(
        text=text,
        function_calls=function_calls or [],
        candidates=candidates,
        usage_metadata=_usage(),
    )


async def _paper_store(tmp_path):
    database = LocalDatabase(tmp_path / "paperloom.db")
    await database.connect()
    store = LocalStore(database)
    paper = PaperRecord(
        id="p_geminisigpaper001",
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
        [ChunkRecord("c_geminisigchunk01", paper.id, 1, 0, "Self-attention replaces recurrence.")],
    )
    return database, store, paper


def _model_parts(contents: list[dict]) -> list[dict]:
    parts: list[dict] = []
    for item in contents:
        if item.get("role") == "model":
            parts.extend(item.get("parts") or [])
    return parts


def test_calls_of_captures_thought_signature_on_tool_call() -> None:
    signature = b"sig-read-pages"
    response = _gemini_response(
        parts=[
            _thought_part("Need the page text.", b"sig-thought"),
            _function_part("get_paper_pages", {"start_page": 1, "end_page": 1}, signature),
        ]
    )
    calls = _calls_of(response)
    captured = ToolCall(
        name=calls[0]["name"],
        args=calls[0]["args"],
        thought_signature=calls[0]["thought_signature"],
    )
    assert captured.name == "get_paper_pages"
    assert captured.thought_signature == signature
    _, contents = _to_gemini_contents(
        [
            {"role": "user", "content": "Read page 1"},
            {
                "role": "assistant",
                "content": None,
                "thought_parts": [{"thought": True, "text": "Need the page text.", "thought_signature": b"sig-thought"}],
                "tool_calls": [
                    {
                        "id": "call_0",
                        "type": "function",
                        "thought_signature": captured.thought_signature,
                        "function": {"name": captured.name, "arguments": '{"start_page":1,"end_page":1}'},
                    }
                ],
            },
            {"role": "tool", "tool_call_id": "call_0", "content": '{"pages":[{"page":1}]}'},
        ]
    )
    model_parts = _model_parts(contents)
    assert model_parts[0]["thought"] is True
    assert model_parts[0]["thought_signature"] == b"sig-thought"
    function_part = next(part for part in model_parts if "function_call" in part)
    assert function_part["thought_signature"] == signature
    assert function_part["function_call"]["name"] == "get_paper_pages"


@pytest.mark.asyncio
async def test_follow_up_generate_reemits_thought_signature(tmp_path) -> None:
    database, store, paper = await _paper_store(tmp_path)
    signature = b"vertex-thought-signature"
    models = _Models(
        [
            _gemini_response(
                parts=[_function_part("get_paper_pages", {"start_page": 1, "end_page": 1}, signature)]
            ),
            _gemini_response(text="Self-attention replaces recurrence [p. 1]."),
        ]
    )
    shim = ManagedGeminiClient(
        ManagedGeminiProvider(
            project="sheiksadi-dev",
            location="global",
            model="gemini-3.8-flash",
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
    assert any(name == "tool_result" for name, _data in events)
    follow_up = models.calls[1]["contents"]
    function_part = next(part for part in _model_parts(follow_up) if "function_call" in part)
    assert function_part["thought_signature"] == signature
    user_turns = [item for item in follow_up if item.get("role") == "user"]
    assert any("function_response" in part for turn in user_turns for part in turn["parts"])


@pytest.mark.asyncio
async def test_parallel_tool_calls_keep_first_thought_signature(tmp_path) -> None:
    database, store, paper = await _paper_store(tmp_path)
    signature = b"parallel-sig"
    models = _Models(
        [
            _gemini_response(
                parts=[
                    _function_part("search_paper", {"query": "attention", "top_k": 3}, signature),
                    _function_part("get_paper_pages", {"start_page": 1, "end_page": 1}),
                ]
            ),
            _gemini_response(text="Self-attention replaces recurrence [p. 1]."),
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
                user_message="Search and read.",
                client=shim,
                model=shim.model,
                provider="gemini",
                exa_key=None,
                x_token=None,
            )
        ]
    finally:
        await database.close()
    assert sum(1 for name, _data in events if name == "tool_result") == 2
    follow_up = models.calls[1]["contents"]
    model_turn = next(item for item in follow_up if item.get("role") == "model" and any("function_call" in part for part in item["parts"]))
    function_parts = [part for part in model_turn["parts"] if "function_call" in part]
    assert [part["function_call"]["name"] for part in function_parts] == ["search_paper", "get_paper_pages"]
    assert function_parts[0]["thought_signature"] == signature
    assert "thought_signature" not in function_parts[1]
    response_turns = [
        item
        for item in follow_up
        if item.get("role") == "user" and any("function_response" in part for part in item["parts"])
    ]
    assert len(response_turns) == 1
    assert [part["function_response"]["name"] for part in response_turns[0]["parts"]] == [
        "search_paper",
        "get_paper_pages",
    ]


@pytest.mark.asyncio
async def test_multi_round_tool_loop_keeps_each_thought_signature(tmp_path) -> None:
    database, store, paper = await _paper_store(tmp_path)
    first = b"round-one-sig"
    second = b"round-two-sig"
    models = _Models(
        [
            _gemini_response(parts=[_function_part("search_paper", {"query": "attention"}, first)]),
            _gemini_response(parts=[_function_part("get_paper_pages", {"start_page": 1, "end_page": 1}, second)]),
            _gemini_response(text="Self-attention replaces recurrence [p. 1]."),
        ]
    )
    shim = ManagedGeminiClient(
        ManagedGeminiProvider(
            project="sheiksadi-dev",
            location="global",
            model="gemini-3.8-flash",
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
                user_message="Find the claim.",
                client=shim,
                model=shim.model,
                provider="gemini",
                exa_key=None,
                x_token=None,
            )
        ]
    finally:
        await database.close()
    assert sum(1 for name, _data in events if name == "tool_result") == 2
    third = models.calls[2]["contents"]
    signatures = [
        part.get("thought_signature")
        for part in _model_parts(third)
        if "function_call" in part
    ]
    assert signatures == [first, second]


@pytest.mark.asyncio
async def test_continue_after_pause_reemits_saved_thought_signature(tmp_path) -> None:
    database, store, paper = await _paper_store(tmp_path)
    signature = b"paused-round-sig"
    models = _Models([_gemini_response(text="Self-attention replaces recurrence [p. 1].")])
    shim = ManagedGeminiClient(
        ManagedGeminiProvider(
            project="sheiksadi-dev",
            location="global",
            model="gemini-3.8-flash",
            client=SimpleNamespace(aio=SimpleNamespace(models=models)),
        )
    )
    history = [
        MessageRecord(
            id="m_usergemini000001",
            thread_id="t_gemini000000001",
            role="user",
            content="Find the claim.",
            created_at="2026-01-01T00:00:00+00:00",
        ),
        MessageRecord(
            id="m_asstgemini000001",
            thread_id="t_gemini000000001",
            role="assistant",
            content=STEP_LIMIT_PAUSE,
            created_at="2026-01-01T00:00:01+00:00",
            tool_trace=[
                {
                    "id": "call_paused",
                    "tool": "search_paper",
                    "args": {"query": "attention"},
                    "result": {"hits": [{"page": 1, "text": "Self-attention replaces recurrence."}]},
                    "status": "done",
                    "step": 0,
                    "thought_signature": encode_signature(signature),
                }
            ],
        ),
    ]
    try:
        events = [
            event
            async for event in iter_react_events(
                store=store,
                paper=paper,
                history=history,
                user_message="Continue",
                client=shim,
                model=shim.model,
                provider="gemini",
                exa_key=None,
                x_token=None,
            )
        ]
    finally:
        await database.close()
    text = "".join(data["text"] for name, data in events if name == "token")
    assert "Self-attention replaces recurrence" in text
    function_part = next(part for part in _model_parts(models.calls[0]["contents"]) if "function_call" in part)
    assert function_part["thought_signature"] == signature
    user_turns = [item for item in models.calls[0]["contents"] if item.get("role") == "user"]
    assert any("function_response" in part for turn in user_turns for part in turn["parts"])


@pytest.mark.asyncio
async def test_generate_failure_logs_status_without_secrets(caplog: pytest.LogCaptureFixture) -> None:
    install_redaction()
    secret = "sk-supersecretvalue1234"

    class Boom(Exception):
        status_code = 400
        headers = {"Authorization": f"Bearer {secret}"}

        def __str__(self) -> str:
            return f"INVALID_ARGUMENT: missing thought_signature {secret}"

    class FailingModels:
        async def generate_content(self, **_kwargs):
            raise Boom()

    provider = ManagedGeminiProvider(
        project="sheiksadi-dev",
        location="global",
        model="gemini-3.8-flash",
        client=SimpleNamespace(aio=SimpleNamespace(models=FailingModels())),
    )
    caplog.set_level(logging.ERROR)
    with pytest.raises(Boom):
        await provider.generate([{"role": "user", "content": "Hi"}])
    assert "status=400" in caplog.text
    assert "missing thought_signature" in caplog.text
    assert secret not in caplog.text
    assert "Authorization" not in caplog.text
    assert "[redacted]" in caplog.text


def test_gemini_helpers_do_not_import_google_sdk() -> None:
    assert "app.agent.llm" in sys.modules
    assert not any(name == "google" or name.startswith("google.genai") for name in sys.modules)
