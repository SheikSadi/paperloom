"""Step-limit pause is stored, and Continue resumes from the saved tool trace."""

from types import SimpleNamespace

import pymupdf
import pytest
from httpx import ASGITransport, AsyncClient

from app.agent.react import MAX_STEPS, STEP_LIMIT_PAUSE
from app.config import Settings
from app.main import create_app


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
        self.closed = False

    async def close(self) -> None:
        self.closed = True


def _chunk(*, content=None, tool_calls=None):
    delta = SimpleNamespace(content=content, tool_calls=tool_calls)
    return SimpleNamespace(choices=[SimpleNamespace(delta=delta, finish_reason=None)])


def _tool(index: int, call_id: str, name: str, arguments: str):
    function = SimpleNamespace(name=name, arguments=arguments)
    return SimpleNamespace(index=index, id=call_id, function=function, thought_signature=None)


def _pdf() -> bytes:
    document = pymupdf.open()
    page = document.new_page()
    page.insert_text((72, 72), "Transformers replace recurrence with self-attention.", fontsize=12)
    data = document.tobytes()
    document.close()
    return data


def _search_rounds() -> list[list]:
    return [
        [
            _chunk(
                tool_calls=[
                    _tool(0, f"call_{index}", "search_paper", '{"query":"attention","top_k":3}')
                ]
            )
        ]
        for index in range(MAX_STEPS)
    ]


@pytest.mark.asyncio
async def test_chat_saves_pause_and_continue_resumes(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    clients: list[_Client] = []
    planned = [
        _search_rounds(),
        [[_chunk(content="Self-attention replaces recurrence [p. 1].")]],
    ]

    async def fake_build(_base_url: str, _api_key: str, **_kwargs) -> _Client:
        client = _Client(planned.pop(0))
        clients.append(client)
        return client

    monkeypatch.setattr("app.agent.router.build_openai_client", fake_build)
    app = create_app(Settings(storage="local", data_dir=tmp_path))
    async with app.router.lifespan_context(app):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            await client.put(
                "/api/settings",
                json={"base_url": "https://1.1.1.1/v1", "api_key": "sk-testsecretvalue12", "model": "gpt-test"},
            )
            uploaded = await client.post(
                "/api/papers/upload",
                files={"file": ("note.pdf", _pdf(), "application/pdf")},
            )
            paper_id = uploaded.json()["id"]
            paused = await client.post(
                "/api/agent/chat",
                json={"paper_id": paper_id, "message": "How is Barzakh different?"},
            )
            assert paused.status_code == 200
            assert STEP_LIMIT_PAUSE in paused.text

            threads = await client.get(f"/api/papers/{paper_id}/threads")
            thread_id = threads.json()["threads"][0]["id"]
            stored = (await client.get(f"/api/threads/{thread_id}")).json()["messages"]
            assert [item["role"] for item in stored] == ["user", "assistant"]
            assert stored[1]["content"] == STEP_LIMIT_PAUSE
            assert len(stored[1]["tool_trace"]) == MAX_STEPS - 1
            assert all(item["status"] == "done" for item in stored[1]["tool_trace"])
            assert all("thought_signature" not in item for item in stored[1]["tool_trace"])

            continued = await client.post(
                "/api/agent/chat",
                json={"paper_id": paper_id, "thread_id": thread_id, "message": "Continue"},
            )
            assert continued.status_code == 200
            assert "Self-attention replaces recurrence" in continued.text

            replayed = clients[1].chat.completions.calls[0]["messages"]
            assert any(item.get("role") == "tool" for item in replayed)
            finished = (await client.get(f"/api/threads/{thread_id}")).json()["messages"]
            assert finished[-1]["role"] == "assistant"
            assert finished[-1]["content"] == "Self-attention replaces recurrence [p. 1]."
            assert finished[-2]["content"] == "Continue"
