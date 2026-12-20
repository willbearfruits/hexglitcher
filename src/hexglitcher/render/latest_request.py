"""Thread-safe latest-wins mailbox shared by interactive render workers."""
from __future__ import annotations

from threading import Lock
from typing import Generic, Optional, TypeVar

T = TypeVar("T")


class LatestRequestMailbox(Generic[T]):
    """Coalesce pending work and identify results invalidated mid-render."""

    def __init__(self) -> None:
        self._lock = Lock()
        self._counter = 0
        self._latest: Optional[tuple[int, T]] = None
        self._scheduled = False

    def submit(self, payload: T) -> tuple[int, bool]:
        """Return (request id, whether the Qt worker should be queued)."""
        with self._lock:
            self._counter += 1
            request_id = self._counter
            self._latest = (request_id, payload)
            should_queue = not self._scheduled
            self._scheduled = True
            return request_id, should_queue

    def take(self) -> Optional[tuple[int, T]]:
        """Atomically take pending work and release the scheduled slot."""
        with self._lock:
            job = self._latest
            self._latest = None
            self._scheduled = False
            return job

    def is_current(self, request_id: int) -> bool:
        with self._lock:
            return request_id == self._counter

    def invalidate(self) -> int:
        """Invalidate in-flight results and discard queued work."""
        with self._lock:
            self._counter += 1
            self._latest = None
            return self._counter
