import os
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from watchdog.observers import Observer
from watchdog.events import FileSystemEventHandler, FileSystemEvent
from sqlmodel import Session

from app.config import settings
from app.db import engine
from app.indexer import scan_file
from app.utils.logger import setup_logger

_logger = setup_logger(__name__)

# Upper bound for the growing delay between attempts to index a file that cannot be read yet.
_MAX_RETRY_DELAY_SEC = 60.0


@dataclass
class _PendingFile:
    """A file waiting to be indexed once it stops changing."""

    signature: Optional[tuple[int, int]]
    due: float
    attempts: int = 0


class PendingFiles:
    """
    Holds new files back until they are completely written, then indexes them.

    A filesystem event arrives as soon as a copy starts, when the file cannot be read yet.
    Files are indexed once their size and modification time stay the same for
    ``WATCHER_SETTLE_SECONDS``, and retried with a growing delay if reading still fails.
    """

    def __init__(self) -> None:
        self._files: dict[Path, _PendingFile] = {}
        self._lock = threading.Lock()

    def add(self, path: Path) -> None:
        """Queue an MP3 file for indexing; other files and already queued ones are ignored."""
        if path.suffix.lower() != ".mp3":
            return
        with self._lock:
            if path not in self._files:
                _logger.info("New file detected: %s", path)
                due = time.monotonic() + settings.WATCHER_SETTLE_SECONDS
                self._files[path] = _PendingFile(_file_signature(path), due)

    def process_due(self) -> None:
        """Index every queued file that has settled."""
        with self._lock:
            now = time.monotonic()
            due = [(path, pending) for path, pending in self._files.items() if pending.due <= now]
        for path, pending in due:
            if self._process(path, pending):
                with self._lock:
                    self._files.pop(path, None)

    @staticmethod
    def _process(path: Path, pending: _PendingFile) -> bool:
        """Handle one due file; return True when it can leave the queue."""
        signature = _file_signature(path)
        if signature is None:
            _logger.info("File disappeared before indexing: %s", path)
            return True
        if signature != pending.signature:
            pending.signature = signature
            pending.attempts = 0
            pending.due = time.monotonic() + settings.WATCHER_SETTLE_SECONDS
            return False

        with Session(engine) as session:
            if scan_file(path, session):
                return True
        pending.attempts += 1
        if pending.attempts >= settings.WATCHER_MAX_ATTEMPTS:
            _logger.error("Giving up on %s after %s attempts", path, pending.attempts)
            return True
        delay = min(settings.WATCHER_SETTLE_SECONDS * 2**pending.attempts, _MAX_RETRY_DELAY_SEC)
        pending.due = time.monotonic() + delay
        return False


def _file_signature(path: Path) -> Optional[tuple[int, int]]:
    """Return the size and modification time of a file, or None if it does not exist."""
    try:
        stat = path.stat()
    except OSError:
        return None
    return stat.st_size, stat.st_mtime_ns


class LibraryHandler(FileSystemEventHandler):
    """
    Event handler for monitoring music library filesystem changes.
    """

    def __init__(self, pending: PendingFiles) -> None:
        super().__init__()
        self._pending = pending

    def on_created(self, event: FileSystemEvent) -> None:
        """
        Handle new file creation.
        """
        if not event.is_directory:
            self._pending.add(Path(os.fsdecode(event.src_path)))

    def on_moved(self, event: FileSystemEvent) -> None:
        """
        Handle file relocation.
        """
        if not event.is_directory:
            _logger.info("File moved: from %s to %s", event.src_path, event.dest_path)
            self._pending.add(Path(os.fsdecode(event.dest_path)))


def start_watcher(library_path: str) -> None:
    """
    Initialize and start the filesystem observer for the music library.

    Args:
        library_path: Absolute path to the library directory to monitor.
    """
    lib = Path(library_path)
    if not lib.exists():
        try:
            lib.mkdir(parents=True, exist_ok=True)
            _logger.info("Created library directory for watcher: %s", lib)
        except OSError as exc:
            _logger.error(
                "Cannot start library watcher — %s does not exist and could not be "
                "created (%s). In Docker, set MUSIC_PATH to the path inside the "
                "container (e.g. /app/library), matching your volume mount.",
                library_path,
                exc,
            )
            return
    if not lib.is_dir():
        _logger.error(
            "Library path is not a directory; skipping watcher: %s", library_path
        )
        return

    pending = PendingFiles()
    event_handler = LibraryHandler(pending)
    observer = Observer()
    observer.schedule(event_handler, str(lib.resolve()), recursive=True)
    observer.start()
    _logger.info("Library watcher started on %s", lib)
    try:
        while True:
            time.sleep(1)
            try:
                pending.process_due()
            except Exception:  # pylint: disable=broad-exception-caught
                # Keep watching: one bad round must not end the background thread.
                _logger.exception("Library watcher could not process new files")
    except KeyboardInterrupt:
        _logger.info("Library watcher stopping...")
        observer.stop()
    observer.join()
