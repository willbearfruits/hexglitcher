"""Background generation of reusable preview frame sequences."""
from __future__ import annotations

from threading import Event, Lock

from PySide6.QtCore import QMetaObject, QObject, Qt, Signal, Slot

from ..engine.animation import (
    DiskPreviewSequenceCache,
    FrameSequence,
    FrameSequenceConfig,
    GenerationCancelled,
)
from ..engine.document import Document


class AnimationSequenceWorker(QObject):
    """Render every frame into a temporary disk cache, one frame at a time."""

    progress = Signal(object, object, object)  # generation id, done, total
    ready = Signal(object, str)                # generation id, cache key
    cancelled = Signal(object, str)
    failed = Signal(object, str, str)           # generation id, cache key, message
    done = Signal(object)

    def __init__(self) -> None:
        super().__init__()
        self._lock = Lock()
        self._job = None
        self._cancel_event: Event | None = None

    def start_generation(self, generation_id: int, document: Document,
                         config: FrameSequenceConfig,
                         cache: DiskPreviewSequenceCache) -> None:
        cancel_event = Event()
        with self._lock:
            if self._cancel_event is not None:
                self._cancel_event.set()
            self._cancel_event = cancel_event
            self._job = (generation_id, document.snapshot(), config, cache, cancel_event)
        QMetaObject.invokeMethod(self, "_process", Qt.ConnectionType.QueuedConnection)

    def cancel(self) -> None:
        with self._lock:
            if self._cancel_event is not None:
                self._cancel_event.set()

    @Slot()
    def _process(self) -> None:
        with self._lock:
            job = self._job
            self._job = None
        if job is None:
            return
        generation_id, document, config, cache, cancel_event = job
        try:
            sequence = FrameSequence(document, config)
            for index in range(config.frames):
                if cancel_event.is_set():
                    raise GenerationCancelled("Preview rendering cancelled")
                # Resume a cancelled/failed render from valid on-disk frames.
                # `get` also detects and rejects a truncated cache entry.
                if cache.get(index) is None:
                    rgba = sequence.frame(index, cancel_event)
                    cache.put(index, rgba, sequence.last_decoded_ok)
                    del rgba
                self.progress.emit(generation_id, index + 1, config.frames)
            if cancel_event.is_set():
                raise GenerationCancelled("Preview rendering cancelled")
            cache.mark_ready()
            self.ready.emit(generation_id, cache.key)
        except GenerationCancelled:
            self.cancelled.emit(generation_id, cache.key)
        except Exception as exc:  # noqa: BLE001
            self.failed.emit(generation_id, cache.key, str(exc))
        finally:
            with self._lock:
                if self._cancel_event is cancel_event:
                    self._cancel_event = None
            self.done.emit(generation_id)
