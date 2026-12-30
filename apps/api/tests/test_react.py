from types import SimpleNamespace

import pytest

from app.adapters.local import LocalDatabase, LocalStore
from app.agent.react import extract_citations, iter_react_events
from app.agent.tools import UNCONFIGURED_EXA, UNCONFIGURED_X, dispatch_tool
from app.models import ChunkRecord, PageRecord, PaperRecord


class _Stream:
    def __init__(self, chunks: list) -> None:
        self._chunks = list(chunks)

    def __aiter__(self):
        return self

    async def __anext__(self):
        if not self._chunks:
            raise StopAsyncIteration
        return self._chunks.pop(0)


class _Completions:
    def __init__(self, rounds: list[list]) -> None:
        self._rounds = rounds
        self.calls: list[dict] = []

    async def create(self, **kwargs):
        self.calls.append(kwargs)
        return _Stream(self._rounds.pop(0))


class _Client:
    def __init__(self, rounds: list[list]) -> None:
        self.chat = SimpleNamespace(completions=_Completions(rounds))


def _chunk(*, content=None, tool_calls=None):
    delta = SimpleNamespace(content=content, tool_calls=tool_calls)
    return SimpleNamespace(choices=[SimpleNamespace(delta=delta, finish_reason=None)])


def _tool(index: int, call_id: str, name: str, arguments: str, thought_signature=None):
    function = SimpleNamespace(name=name, arguments=arguments)
    return SimpleNamespace(index=index, id=call_id, function=function, thought_signature=thought_signature)


@pytest.fixture
async def paper_store(tmp_path):
    database = LocalDatabase(tmp_path / "paperloom.db")
    await database.connect()
    store = LocalStore(database)
    paper = PaperRecord(
        id="p_reactpaper000001",
        source="upload",
        title="Attention Is All You Need",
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
        [PageRecord(paper.id, 1, "Transformers replace recurrence with self-attention.", "# Attention")],
        [
            ChunkRecord(
                id="c_reactchunk000001",
                paper_id=paper.id,
                page=1,
                chunk_index=0,
                text="Transformers replace recurrence with self-attention.",
            )
        ],
    )
    try:
        yield store, paper
    finally:
        await database.close()


@pytest.mark.asyncio
async def test_react_loop_runs_search_and_cites_the_page(paper_store) -> None:
    store, paper = paper_store
    rounds = [
        [
            _chunk(
                tool_calls=[
                    _tool(
                        0,
                        "call_search",
                        "search_paper",
                        '{"paper_id":"wrong","query":"attention","top_k":3}',
                    )
                ]
            )
        ],
        [
            _chunk(content="Self-attention replaces recurrence "),
            _chunk(content="[p. 1]."),
        ],
    ]
    client = _Client(rounds)
    events = [
        event
        async for event in iter_react_events(
            store=store,
            paper=paper,
            history=[],
            user_message="What replaces recurrence?",
            client=client,
            model="gpt-4o-mini",
            provider="openai",
            exa_key=None,
            x_token=None,
        )
    ]
    names = [name for name, _data in events]
    assert "tool_start" in names
    assert "tool_result" in names
    assert "token" in names
    assert names[-1] == "citations"
    result = next(data for name, data in events if name == "tool_result")
    assert result["tool"] == "search_paper"
    assert result["result"]["hits"][0]["page"] == 1
    assert "self-attention" in result["result"]["hits"][0]["text"]
    text = "".join(data["text"] for name, data in events if name == "token")
    assert text == "Self-attention replaces recurrence [p. 1]."
    citations = next(data for name, data in events if name == "citations")
    assert citations["pages"] == [1]
    assert client.chat.completions.calls[0]["stream"] is True
    assert client.chat.completions.calls[0]["model"] == "gpt-4o-mini"


@pytest.mark.asyncio
async def test_openai_provider_strips_thought_signature(paper_store) -> None:
    store, paper = paper_store
    rounds = [
        [
            _chunk(
                tool_calls=[
                    _tool(
                        0,
                        "call_search",
                        "search_paper",
                        '{"query":"attention","top_k":3}',
                        thought_signature=b"should-not-be-sent",
                    )
                ]
            )
        ],
        [_chunk(content="Self-attention replaces recurrence [p. 1].")],
    ]
    client = _Client(rounds)
    events = [
        event
        async for event in iter_react_events(
            store=store,
            paper=paper,
            history=[],
            user_message="What replaces recurrence?",
            client=client,
            model="gpt-4o-mini",
            provider="openai",
            exa_key=None,
            x_token=None,
        )
    ]
    assert any(name == "tool_result" for name, _data in events)
    follow_up = client.chat.completions.calls[1]["messages"]
    assistant = next(item for item in follow_up if item.get("role") == "assistant" and item.get("tool_calls"))
    assert "thought_parts" not in assistant
    assert all("thought_signature" not in call for call in assistant["tool_calls"])


@pytest.mark.asyncio
async def test_unconfigured_web_and_x_tools_are_explicit(paper_store) -> None:
    store, paper = paper_store
    web = await dispatch_tool(
        "web_search",
        {"query": "transformer paper"},
        store=store,
        paper_id=paper.id,
        exa_key=None,
        x_token=None,
    )
    posts = await dispatch_tool(
        "x_search",
        {"query": "transformer paper"},
        store=store,
        paper_id=paper.id,
        exa_key=None,
        x_token=None,
    )
    assert web["configured"] is False
    assert web["message"] == UNCONFIGURED_EXA
    assert posts["configured"] is False
    assert posts["message"] == UNCONFIGURED_X


@pytest.mark.asyncio
async def test_missing_api_key_and_gemini_stub_do_not_call_a_model(paper_store) -> None:
    store, paper = paper_store
    missing = [
        event
        async for event in iter_react_events(
            store=store,
            paper=paper,
            history=[],
            user_message="Hello",
            client=None,
            model="gpt-4o-mini",
            provider="openai",
            exa_key=None,
            x_token=None,
        )
    ]
    assert missing[0][0] == "error"
    assert "API key" in missing[0][1]["message"]

    gemini = [
        event
        async for event in iter_react_events(
            store=store,
            paper=paper,
            history=[],
            user_message="Hello",
            client=None,
            model="gemini-4-hydrogen",
            provider="gemini",
            exa_key=None,
            x_token=None,
        )
    ]
    assert gemini[0][0] == "error"
    assert "Milestone 3" in gemini[0][1]["message"]


def test_extract_citations_is_stable() -> None:
    assert extract_citations("See [p. 2] and again [p. 2], then [p. 14].") == [2, 14]


@pytest.mark.asyncio
async def test_one_step_turn_preloads_pages_and_answers_without_tools(paper_store) -> None:
    from app.agent.react import FINAL_STEP_INSTRUCTION, estimate_tokens
    from app.billing.spend_cap import HOLD_INPUT_TOKENS_PER_STEP

    store, paper = paper_store
    client = _Client([[_chunk(content="Self-attention replaces recurrence [p. 1].")]])
    events = [
        event
        async for event in iter_react_events(
            store=store,
            paper=paper,
            history=[],
            user_message="What replaces recurrence?",
            client=client,
            model="gpt-4o-mini",
            provider="openai",
            exa_key=None,
            x_token=None,
            max_steps=1,
            input_token_budget=HOLD_INPUT_TOKENS_PER_STEP,
        )
    ]
    call = client.chat.completions.calls[0]
    assert call["tools"] is None
    joined = "\n".join(str(item.get("content") or "") for item in call["messages"])
    assert "self-attention" in joined or "Attention" in joined
    assert "[p. 1]" in joined
    assert FINAL_STEP_INSTRUCTION in joined
    assert estimate_tokens(joined) <= HOLD_INPUT_TOKENS_PER_STEP
    assert not any(name == "tool_start" for name, _data in events)
    text = "".join(data["text"] for name, data in events if name == "token")
    assert "Self-attention replaces recurrence [p. 1]." in text
    citations = next(data for name, data in events if name == "citations")
    assert citations["pages"] == [1]


@pytest.mark.asyncio
async def test_final_step_answers_without_a_tool_call(paper_store) -> None:
    store, paper = paper_store
    rounds = [
        [
            _chunk(
                tool_calls=[
                    _tool(0, "call_search", "search_paper", '{"query":"attention","top_k":3}')
                ]
            )
        ],
        [_chunk(content="Self-attention replaces recurrence [p. 1].")],
    ]
    client = _Client(rounds)
    events = [
        event
        async for event in iter_react_events(
            store=store,
            paper=paper,
            history=[],
            user_message="What replaces recurrence?",
            client=client,
            model="gpt-4o-mini",
            provider="openai",
            exa_key=None,
            x_token=None,
            max_steps=2,
        )
    ]
    assert client.chat.completions.calls[0]["tools"]
    assert client.chat.completions.calls[1]["tools"] is None
    assert sum(1 for name, _data in events if name == "tool_start") == 1
    text = "".join(data["text"] for name, data in events if name == "token")
    assert "Self-attention replaces recurrence [p. 1]." in text


@pytest.mark.asyncio
async def test_step_limit_and_length_limit_are_announced(paper_store) -> None:
    from app.agent.react import STEP_LIMIT_NOTICE, TRUNCATED_NOTICE

    store, paper = paper_store
    limited = _Client(
        [
            [
                _chunk(content="Partial answer so far."),
                _chunk(
                    tool_calls=[
                        _tool(0, "call_search", "search_paper", '{"query":"attention","top_k":3}')
                    ]
                ),
            ]
        ]
    )
    # The final step is sent without tools. A model that still returns a tool
    # call leaves the partial text, and the stop notice must still appear.
    events = [
        event
        async for event in iter_react_events(
            store=store,
            paper=paper,
            history=[],
            user_message="What replaces recurrence?",
            client=limited,
            model="gpt-4o-mini",
            provider="openai",
            exa_key=None,
            x_token=None,
            max_steps=1,
        )
    ]
    text = "".join(data["text"] for name, data in events if name == "token")
    assert "Partial answer so far." in text
    assert STEP_LIMIT_NOTICE in text
    assert not any(name == "tool_start" for name, _data in events)

    cut = SimpleNamespace(
        choices=[SimpleNamespace(delta=SimpleNamespace(content="Cut off mid", tool_calls=None), finish_reason="MAX_TOKENS")]
    )
    truncated_client = _Client([[cut]])
    truncated_events = [
        event
        async for event in iter_react_events(
            store=store,
            paper=paper,
            history=[],
            user_message="What replaces recurrence?",
            client=truncated_client,
            model="gpt-4o-mini",
            provider="openai",
            exa_key=None,
            x_token=None,
            max_steps=1,
        )
    ]
    truncated_text = "".join(data["text"] for name, data in truncated_events if name == "token")
    assert "Cut off mid" in truncated_text
    assert TRUNCATED_NOTICE in truncated_text
