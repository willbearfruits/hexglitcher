"""Qt worker for GIF generation and encoding."""
from __future__ import annotations

from threading import Event

from PySide6.QtCore import QObject, Signal, Slot

from ..engine.animation import GenerationCancelled
from ..engine.document import Document
from ..io.export import export_animation


class GifExportWorker(QObject):
    progress = Signal(object, object)
    succeeded = Signal(object)
    failed = Signal(str)
    cancelled = Signal()
    done = Signal()

    def __init__(self, doc: Document, path: str, options: dict) -> None:
        super().__init__()
        self._doc = doc
        self._path = path
        self._options = dict(options)
        self.cancel_event = Event()

    @Slot()
    def run(self) -> None:
        try:
            count = export_animation(
                self._doc, self._path, progress=self.progress.emit,
                cancel_event=self.cancel_event, **self._options,
            )
            self.succeeded.emit(count)
        except GenerationCancelled:
            self.cancelled.emit()
        except Exception as exc:  # noqa: BLE001
            self.failed.emit(str(exc))
        finally:
            self.done.emit()
