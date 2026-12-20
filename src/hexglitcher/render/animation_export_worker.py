"""Background worker for GIF, PNG sequence, animation MP4 and source-video exports."""
from __future__ import annotations

from threading import Event

from PySide6.QtCore import QObject, Signal, Slot

from ..engine.animation import GenerationCancelled
from ..engine.document import Document


class AnimationExportWorker(QObject):
    progress = Signal(object, object, str)
    succeeded = Signal(str, object)
    failed = Signal(str)
    cancelled = Signal()
    done = Signal()

    def __init__(self, document: Document, kind: str, path: str,
                 options: dict) -> None:
        super().__init__()
        self._document = document.snapshot()
        self._kind = str(kind)
        self._path = path
        self._options = dict(options)
        self.cancel_event = Event()

    @Slot()
    def run(self) -> None:
        try:
            progress = lambda done, total: self.progress.emit(
                done, total, self._phase(done, total))
            if self._kind == "gif":
                from ..io.export import export_animation
                count = export_animation(
                    self._document, self._path, progress=progress,
                    cancel_event=self.cancel_event, **self._options)
            elif self._kind == "png":
                from ..io.animation_export import export_png_sequence
                count = export_png_sequence(
                    self._document, self._path, progress=progress,
                    cancel_event=self.cancel_event, **self._options)
            elif self._kind == "mp4":
                from ..io.animation_export import export_animation_mp4
                count = export_animation_mp4(
                    self._document, self._path, progress=progress,
                    cancel_event=self.cancel_event, **self._options)
            elif self._kind == "video":
                from ..io.animation_export import export_video
                count = export_video(
                    self._document, self._path, progress=progress,
                    cancel_event=self.cancel_event, **self._options)
            else:
                raise ValueError(f"Unknown export type: {self._kind}")
            self.succeeded.emit(self._path, count)
        except GenerationCancelled:
            self.cancelled.emit()
        except Exception as exc:  # noqa: BLE001
            self.failed.emit(str(exc))
        finally:
            self.done.emit()

    def _phase(self, done: int, total: int) -> str:
        if self._kind == "gif":
            base = int(self._options.get("frames", 24))
            return "Rendering" if done <= base else "Encoding"
        if self._kind == "png":
            return "Rendering and writing PNG frames"
        return "Rendering and encoding video"
