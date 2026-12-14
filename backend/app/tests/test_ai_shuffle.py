"""Tests for the Groq request behind AI shuffle (no network)."""
import json

import httpx
import pytest

from app.config import settings
from app.services import ai_shuffle


@pytest.fixture(name="groq")
def _groq(monkeypatch: pytest.MonkeyPatch) -> dict:
    """Answer Groq calls from ``reply`` and record the request body in ``sent``."""
    state: dict = {"reply": "[]", "sent": None}

    def handler(request: httpx.Request) -> httpx.Response:
        state["sent"] = json.loads(request.content)
        return httpx.Response(200, json={"choices": [{"message": {"content": state["reply"]}}]})

    real_client = httpx.AsyncClient
    monkeypatch.setattr(
        ai_shuffle.httpx,
        "AsyncClient",
        lambda **kwargs: real_client(transport=httpx.MockTransport(handler), **kwargs),
    )
    monkeypatch.setattr(settings, "GROQ_API_KEY", "test-key")
    return state


async def test_suggestions_request_leaves_room_for_reasoning(groq: dict) -> None:
    """The token limit must cover the reasoning tokens of the GPT-OSS models."""
    await ai_shuffle.get_ai_suggestions([{"artist": "Queen", "title": "Innuendo"}])

    assert groq["sent"]["model"] == settings.GROQ_MODEL
    assert groq["sent"]["max_completion_tokens"] >= 4096
    assert groq["sent"]["reasoning_effort"] == "low"
    assert "Queen - Innuendo" in groq["sent"]["messages"][0]["content"]


async def test_suggestions_parse_fenced_json_and_skip_incomplete_rows(groq: dict) -> None:
    """Markdown fences are removed and rows without an artist or title are dropped."""
    groq["reply"] = '```json\n[{"artist": "Pink Floyd", "title": "Time"}, {"artist": "Queen"}]\n```'

    assert await ai_shuffle.get_ai_suggestions([]) == [{"artist": "Pink Floyd", "title": "Time"}]
