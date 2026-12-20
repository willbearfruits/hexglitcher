"""Latest-wins Qt worker for interactive animation preview frames."""
from __future__ import annotations

import logging

from PySide6.QtCore import QMetaObject, QObject, Qt, Signal, Slot

from ..engine.animation import DiskPreviewSequenceCache
from .latest_request import LatestRequestMailbox
from .worker import ndarray_to_qimage

_LOG = logging.getLogger("hexglitcher.animation_preview")


class AnimationPreviewWorker(QObject):
    # Indices and request IDs use Python objects so frames above 2^31 do not
    # overflow Qt's signed 32-bit `int` signal type.
    frameReady = Signal(object, object, object, bool)  # QImage, request id, frame index, decoded ok
    renderFailed = Signal(object, object, str)         # request id, frame index, message

    def __init__(self) -> None:
        super().__init__()
        self._mailbox: LatestRequestMailbox[tuple] = LatestRequestMailbox()

    def submit(self, cache: DiskPreviewSequenceCache, index: int) -> int:
        payload = (cache, int(index))
        request_id, should_queue = self._mailbox.submit(payload)
        if should_queue:
            QMetaObject.invokeMethod(self, "_process", Qt.ConnectionType.QueuedConnection)
        return request_id

    def invalidate(self) -> None:
        self._mailbox.invalidate()

    @Slot()
    def _process(self) -> None:
        job = self._mailbox.take()
        if job is None:
            return
        request_id, (cache, index) = job
        try:
            cached = cache.get(index)
            if cached is None:
                # Playback and scrubbing never fall back to frame generation.
                if self._mailbox.is_current(request_id):
                    self.renderFailed.emit(request_id, index,
                                           "frame is absent or unreadable in preview cache")
                return
            rgba, decoded_ok = cached
            if not self._mailbox.is_current(request_id):
                return
            self.frameReady.emit(ndarray_to_qimage(rgba), request_id, index, decoded_ok)
        except Exception as exc:  # noqa: BLE001
            _LOG.exception("animation preview render failed (frame %d)", index)
            if self._mailbox.is_current(request_id):
                self.renderFailed.emit(request_id, index, str(exc))
