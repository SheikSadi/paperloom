from types import SimpleNamespace

import pytest

from app.adapters.local import LocalDatabase, LocalStore
from app.agent.react import (
    MAX_STEPS,
    STEP_LIMIT_PAUSE,
    extract_citations,
    history_messages,
    iter_react_events,
)
from app.agent.tools import UNCONFIGURED_EXA, UNCONFIGURED_X, dispatch_tool
from app.models import ChunkRecord, MessageRecord, PageRecord, PaperRecord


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


def _search_round(call_id: str) -> list:
    return [
        _chunk(
            tool_calls=[
                _tool(
                    0,
                    call_id,
                    "search_paper",
                    '{"query":"attention","top_k":3}',
                )
            ]
        )
    ]


@pytest.mark.asyncio
async def test_react_pauses_when_every_step_is_a_tool_call(paper_store) -> None:
    store, paper = paper_store
    rounds = [_search_round(f"call_{index}") for index in range(MAX_STEPS)]
    client = _Client(rounds)
    events = [
        event
        async for event in iter_react_events(
            store=store,
            paper=paper,
            history=[],
            user_message="How is Barzakh different?",
            client=client,
            model="gpt-4o-mini",
            provider="openai",
            exa_key=None,
            x_token=None,
        )
    ]
    assert len(client.chat.completions.calls) == MAX_STEPS
    assert sum(1 for name, _data in events if name == "tool_result") == MAX_STEPS
    text = "".join(data["text"] for name, data in events if name == "token")
    assert text == STEP_LIMIT_PAUSE
    starts = [data for name, data in events if name == "tool_start"]
    assert [item["step"] for item in starts] == list(range(MAX_STEPS))
    assert events[-1][0] == "citations"


@pytest.mark.asyncio
async def test_react_continue_replays_saved_tool_progress(paper_store) -> None:
    store, paper = paper_store
    history = [
        MessageRecord(
            id="m_userpause0000001",
            thread_id="t_pause0000000001",
            role="user",
            content="How is Barzakh different?",
            created_at="2026-01-01T00:00:00+00:00",
        ),
        MessageRecord(
            id="m_asstpause0000001",
            thread_id="t_pause0000000001",
            role="assistant",
            content=STEP_LIMIT_PAUSE,
            created_at="2026-01-01T00:00:01+00:00",
            tool_trace=[
                {
                    "id": "call_saved",
                    "tool": "search_paper",
                    "args": {"query": "attention", "top_k": 3},
                    "result": {"hits": [{"page": 1, "text": "self-attention"}]},
                    "status": "done",
                    "step": 0,
                }
            ],
        ),
    ]
    replayed = history_messages(history)
    assert any(item.get("role") == "tool" and "self-attention" in str(item.get("content")) for item in replayed)

    client = _Client([[_chunk(content="Barzakh is an isthmus between two realms [p. 1].")]])
    events = [
        event
        async for event in iter_react_events(
            store=store,
            paper=paper,
            history=history,
            user_message="Continue",
            client=client,
            model="gpt-4o-mini",
            provider="openai",
            exa_key=None,
            x_token=None,
        )
    ]
    sent = client.chat.completions.calls[0]["messages"]
    assert any(item.get("role") == "tool" and "self-attention" in str(item.get("content")) for item in sent)
    assert any(item.get("role") == "assistant" and item.get("content") == STEP_LIMIT_PAUSE for item in sent)
    assert sent[-1] == {"role": "user", "content": "Continue"}
    text = "".join(data["text"] for name, data in events if name == "token")
    assert text == "Barzakh is an isthmus between two realms [p. 1]."
    assert STEP_LIMIT_PAUSE not in text


@pytest.mark.asyncio
async def test_legacy_empty_pause_still_replays_tool_results(paper_store) -> None:
    store, paper = paper_store
    history = [
        MessageRecord(
            id="m_userlegacy000001",
            thread_id="t_legacy000000001",
            role="user",
            content="How is Barzakh different?",
            created_at="2026-01-01T00:00:00+00:00",
        ),
        MessageRecord(
            id="m_asstlegacy000001",
            thread_id="t_legacy000000001",
            role="assistant",
            content="",
            created_at="2026-01-01T00:00:01+00:00",
            tool_trace=[
                {
                    "id": "call_legacy",
                    "tool": "get_paper_pages",
                    "args": {"start_page": 1, "end_page": 1},
                    "result": {"pages": [{"page": 1, "text": "Transformers replace recurrence with self-attention."}]},
                    "status": "done",
                }
            ],
        ),
    ]
    client = _Client([[_chunk(content="The page says transformers replace recurrence [p. 1].")]])
    events = [
        event
        async for event in iter_react_events(
            store=store,
            paper=paper,
            history=history,
            user_message="Continue",
            client=client,
            model="gpt-4o-mini",
            provider="openai",
            exa_key=None,
            x_token=None,
        )
    ]
    sent = client.chat.completions.calls[0]["messages"]
    assert any(
        item.get("role") == "tool" and "Transformers replace recurrence" in str(item.get("content"))
        for item in sent
    )
    text = "".join(data["text"] for name, data in events if name == "token")
    assert "transformers replace recurrence" in text.lower()
