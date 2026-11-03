"""Tests for the standalone browser games served by the web frontend."""

from fastapi.testclient import TestClient

from app.main import app


def test_zebra_game_served() -> None:
    """The /zebra route returns the Zebra Logic HTML page."""
    client = TestClient(app)
    response = client.get("/zebra")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    assert "<title>Zebra Logic</title>" in response.text
