"""Unit tests for the library watcher queue, the indexer result, and the web UI security policy."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from watchdog.events import DirCreatedEvent, FileCreatedEvent, FileMovedEvent

from app import indexer, watcher
from app.config import settings
from app.main import app


class _Clock:
    """Replaces ``time.monotonic`` so tests do not have to wait."""

    def __init__(self) -> None:
        self.now = 100.0

    def monotonic(self) -> float:
        return self.now


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> _Clock:
    """Provide a controllable clock and fixed watcher settings."""
    fake = _Clock()
    monkeypatch.setattr(watcher.time, "monotonic", fake.monotonic)
    monkeypatch.setattr(settings, "WATCHER_SETTLE_SECONDS", 3.0)
    monkeypatch.setattr(settings, "WATCHER_MAX_ATTEMPTS", 3)
    return fake


@pytest.fixture
def scans(monkeypatch: pytest.MonkeyPatch) -> dict:
    """Replace ``scan_file`` with a recorder whose result can be changed."""
    record: dict = {"paths": [], "result": True}

    def _scan(path: Path, _session: object) -> bool:
        record["paths"].append(path)
        return record["result"]

    monkeypatch.setattr(watcher, "scan_file", _scan)
    return record


def _advance(clock: _Clock, pending: watcher.PendingFiles, seconds: float) -> None:
    clock.now += seconds
    pending.process_due()


def test_watcher_waits_until_file_stops_growing(clock: _Clock, scans: dict, tmp_path: Path) -> None:
    song = tmp_path / "song.mp3"
    song.write_bytes(b"a")
    pending = watcher.PendingFiles()
    pending.add(song)

    _advance(clock, pending, 1)
    assert scans["paths"] == []
    song.write_bytes(b"ab")
    _advance(clock, pending, 3)
    assert scans["paths"] == []
    _advance(clock, pending, 3)
    assert scans["paths"] == [song]
    _advance(clock, pending, 100)
    assert scans["paths"] == [song]


def test_watcher_retries_unreadable_file(clock: _Clock, scans: dict, tmp_path: Path) -> None:
    song = tmp_path / "song.mp3"
    song.write_bytes(b"a")
    pending = watcher.PendingFiles()
    pending.add(song)
    scans["result"] = False

    _advance(clock, pending, 3)
    _advance(clock, pending, 5)
    assert len(scans["paths"]) == 1
    scans["result"] = True
    _advance(clock, pending, 1)
    assert len(scans["paths"]) == 2
    _advance(clock, pending, 1000)
    assert len(scans["paths"]) == 2


def test_watcher_gives_up_after_max_attempts(clock: _Clock, scans: dict, tmp_path: Path) -> None:
    song = tmp_path / "song.mp3"
    song.write_bytes(b"a")
    pending = watcher.PendingFiles()
    pending.add(song)
    scans["result"] = False

    for _ in range(10):
        _advance(clock, pending, 1000)
    assert len(scans["paths"]) == 3


def test_watcher_forgets_deleted_file(clock: _Clock, scans: dict, tmp_path: Path) -> None:
    song = tmp_path / "song.mp3"
    song.write_bytes(b"a")
    pending = watcher.PendingFiles()
    pending.add(song)
    song.unlink()

    _advance(clock, pending, 3)
    assert scans["paths"] == []


def test_watcher_handler_queues_created_and_moved_mp3(clock: _Clock, scans: dict, tmp_path: Path) -> None:
    created, moved = tmp_path / "created.mp3", tmp_path / "moved.MP3"
    for path in (created, moved, tmp_path / "cover.jpg"):
        path.write_bytes(b"a")
    pending = watcher.PendingFiles()
    handler = watcher.LibraryHandler(pending)
    handler.on_created(FileCreatedEvent(str(created)))
    handler.on_created(FileCreatedEvent(str(tmp_path / "cover.jpg")))
    handler.on_created(DirCreatedEvent(str(tmp_path / "album.mp3")))
    handler.on_moved(FileMovedEvent(str(tmp_path / "moved.part"), str(moved)))

    _advance(clock, pending, 3)
    assert scans["paths"] == [created, moved]


def test_scan_file_reports_unreadable_file(tmp_path: Path) -> None:
    class _EmptySession:
        def exec(self, _statement: object) -> "_EmptySession":
            return self

        def first(self) -> None:
            return None

    broken = tmp_path / "broken.mp3"
    broken.write_bytes(b"")
    assert indexer.scan_file(broken, _EmptySession()) is False
    assert indexer.scan_file(tmp_path / "cover.jpg", _EmptySession()) is True


def test_security_policy_allows_web_font() -> None:
    policy = TestClient(app).get("/").headers["Content-Security-Policy"]
    assert "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com;" in policy
    assert "font-src 'self' https://fonts.gstatic.com;" in policy
