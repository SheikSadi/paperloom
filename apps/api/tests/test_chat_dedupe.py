"""Failed turns keep one user line and a clean assistant error."""

import pymupdf
import pytest
from httpx import ASGITransport, AsyncClient

from app.config import Settings
from app.main import create_app


def _pdf() -> bytes:
    document = pymupdf.open()
    page = document.new_page()
    page.insert_text((72, 72), "A failed turn still belongs to this paper.", fontsize=12)
    data = document.tobytes()
    document.close()
    return data


@pytest.mark.asyncio
async def test_failed_turn_does_not_duplicate_the_user_message(tmp_path) -> None:
    app = create_app(Settings(storage="local", data_dir=tmp_path))
    async with app.router.lifespan_context(app):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            uploaded = await client.post(
                "/api/papers/upload",
                files={"file": ("note.pdf", _pdf(), "application/pdf")},
            )
            paper_id = uploaded.json()["id"]
            first = await client.post(
                "/api/agent/chat",
                json={"paper_id": paper_id, "message": "What does this page say?"},
            )
            assert first.status_code == 200
            assert "Add an API key" in first.text

            threads = await client.get(f"/api/papers/{paper_id}/threads")
            thread_id = threads.json()["threads"][0]["id"]
            history = await client.get(f"/api/threads/{thread_id}")
            messages = history.json()["messages"]
            assert [item["role"] for item in messages] == ["user", "assistant"]
            assert messages[0]["content"] == "What does this page say?"
            assert "Add an API key" in messages[1]["content"]

            retry = await client.post(
                "/api/agent/chat",
                json={
                    "paper_id": paper_id,
                    "thread_id": thread_id,
                    "message": "What does this page say?",
                },
            )
            assert retry.status_code == 200
            again = await client.get(f"/api/threads/{thread_id}")
            roles = [item["role"] for item in again.json()["messages"]]
            users = [item for item in again.json()["messages"] if item["role"] == "user"]
            assert roles == ["user", "assistant", "user", "assistant"]
            assert len(users) == 2


@pytest.mark.asyncio
async def test_retry_reuses_an_orphaned_user_message(tmp_path) -> None:
    app = create_app(Settings(storage="local", data_dir=tmp_path))
    async with app.router.lifespan_context(app):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            uploaded = await client.post(
                "/api/papers/upload",
                files={"file": ("note.pdf", _pdf(), "application/pdf")},
            )
            paper_id = uploaded.json()["id"]
            store = app.state.services.store
            from app.clock import utcnow_iso
            from app.models import MessageRecord, ThreadRecord
            from app.papers.service import new_id

            thread_id = new_id("t")
            await store.create_thread(
                ThreadRecord(
                    id=thread_id,
                    paper_id=paper_id,
                    title=" orphan",
                    created_at=utcnow_iso(),
                )
            )
            await store.add_message(
                MessageRecord(
                    id=new_id("m"),
                    thread_id=thread_id,
                    role="user",
                    content="Explain the figure.",
                    created_at=utcnow_iso(),
                )
            )
            response = await client.post(
                "/api/agent/chat",
                json={"paper_id": paper_id, "thread_id": thread_id, "message": "Explain the figure."},
            )
            assert response.status_code == 200
            history = await client.get(f"/api/threads/{thread_id}")
            messages = history.json()["messages"]
            assert [item["role"] for item in messages] == ["user", "assistant"]
            assert messages[0]["content"] == "Explain the figure."


@pytest.mark.asyncio
async def test_ssrf_rejection_persists_the_assistant_error(tmp_path) -> None:
    app = create_app(Settings(storage="local", data_dir=tmp_path))
    async with app.router.lifespan_context(app):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            saved = await client.put(
                "/api/settings",
                json={
                    "base_url": "http://169.254.169.254/v1",
                    "api_key": "sk-testsecretvalue12",
                    "model": "gpt-test",
                },
            )
            assert saved.status_code == 200
            uploaded = await client.post(
                "/api/papers/upload",
                files={"file": ("note.pdf", _pdf(), "application/pdf")},
            )
            paper_id = uploaded.json()["id"]
            response = await client.post(
                "/api/agent/chat",
                json={"paper_id": paper_id, "message": "hello"},
            )
            assert response.status_code == 200
            assert "blocked" in response.text.lower() or "not allowed" in response.text.lower()

            threads = await client.get(f"/api/papers/{paper_id}/threads")
            thread_id = threads.json()["threads"][0]["id"]
            history = await client.get(f"/api/threads/{thread_id}")
            messages = history.json()["messages"]
            assert [item["role"] for item in messages] == ["user", "assistant"]
            assert messages[0]["content"] == "hello"
            assert messages[1]["content"]
            assert "blocked" in messages[1]["content"].lower() or "not allowed" in messages[1]["content"].lower()
