"""Inline animation render, cache-only playback, and frame navigation."""
from __future__ import annotations

import time
from typing import Optional

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QImage
from PySide6.QtWidgets import (
    QComboBox,
    QDoubleSpinBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSlider,
    QSpinBox,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from ..engine.animation import (
    AnimationMode,
    DiskPreviewSequenceCache,
    FrameSequenceConfig,
    document_fingerprint,
    sequence_cache_key,
)
from ..engine.document import Document
from ..engine.video import SourceVideo
from ..render.animation_preview_worker import AnimationPreviewWorker
from ..render.animation_sequence_worker import AnimationSequenceWorker
from .large_integer import LargeIntegerField
from .evolution_editor import EvolutionEditor

_LEVEL = {"Excellent": 0, "Good": 1, "Limited": 2, "Unstable": 3, "Unknown": 4}
_STABILITY = {
    "pixel.noise": ("Excellent", "Fixed seeded spatial noise field; amplitude evolves."),
    "pixel.channel_shift": ("Good", "Deterministic offsets; integer pixel steps."),
    "pixel.row_shift": ("Good", "Evolution uses a smooth deterministic row/time field."),
    "pixel.sort": ("Limited", "Threshold crossings change sorted spans discretely."),
    "decoder.wrong_width": ("Limited", "Byte offsets are quantized and may change decoded layout."),
    "decoder.planar": ("Limited", "Byte-plane shifts are quantized."),
    "jpeg.quant_scale": ("Limited", "JPEG quantization steps and decode changes are discrete."),
}
_SLIDER_STEPS = 1_000_000


class AnimationPreviewPanel(QWidget):
    """Animation controls embedded below the main canvas.

    Rendering builds a complete disk-backed sequence. Playback and seeking
    only ask the cache reader for frames and never submit work to FrameSequence.
    """

    frameReady = Signal(object, bool)  # QImage, decoded successfully
    previewStateChanged = Signal(bool)
    evolutionRulesChanged = Signal(object)

    def __init__(self, worker: AnimationPreviewWorker,
                 render_worker: AnimationSequenceWorker, parent=None) -> None:
        super().__init__(parent)
        self._worker = worker
        self._render_worker = render_worker
        self._document: Optional[Document] = None
        self._document_uid: Optional[str] = None
        self._document_fingerprint: Optional[str] = None
        self._active = False
        self._cache: Optional[DiskPreviewSequenceCache] = None
        self._cache_key: Optional[str] = None
        self._generation_id = 0
        self._latest_request_id = 0
        self._rendering = False
        self._failed_message: Optional[str] = None
        self._playback_started = False
        self._paused = False
        self._evolution_editor: Optional[EvolutionEditor] = None
        self._play_anchor_time = 0.0
        self._play_anchor_frame = 0

        root = QVBoxLayout(self)
        root.setContentsMargins(8, 6, 8, 6)
        settings = QHBoxLayout()
        self._mode = QComboBox()
        self._mode.addItem("Static", AnimationMode.STATIC)
        self._mode.addItem("Random", AnimationMode.RANDOM)
        self._mode.addItem("Evolution", AnimationMode.EVOLUTION)
        self._evolution_button = QPushButton("Evolution Editor")
        self._evolution_button.setToolTip("Configure independent animation rules per effect parameter.")
        self._seed = QSpinBox()
        self._seed.setRange(-2_147_483_648, 2_147_483_647)
        self._seed.setKeyboardTracking(False)
        self._fps = QDoubleSpinBox()
        self._fps.setRange(0.001, 1_000_000.0)
        self._fps.setDecimals(3)
        self._fps.setValue(12)
        self._fps.setSingleStep(1.0)
        self._fps.setKeyboardTracking(False)
        self._frames = LargeIntegerField(24, 2)
        self._frames.setToolTip("Frame count. The input accepts large Python integers.")
        for label, widget in (("Mode", self._mode), ("Base Seed", self._seed),
                              ("FPS", self._fps), ("Frames", self._frames)):
            settings.addWidget(QLabel(label))
            settings.addWidget(widget)
        settings.addWidget(self._evolution_button)
        settings.addStretch(1)
        root.addLayout(settings)

        transport = QHBoxLayout()
        self._render = QPushButton("Render Preview")
        self._render.setToolTip("Render and cache every frame for playback.")
        self._play = QToolButton()
        self._play.setText("▶ Play")
        self._play.setCheckable(True)
        self._play.setEnabled(False)
        self._stop = QPushButton("■ Stop")
        self._previous = QPushButton("◀ Frame")
        self._next = QPushButton("Frame ▶")
        self._timeline = QSlider(Qt.Orientation.Horizontal)
        self._frame_number = LargeIntegerField(1, 1)
        self._frame_number.setToolTip("Enter an exact 1-based frame number.")
        self._frame_info = QLabel("Frame 1 / 24 · 00:00.00 / 00:02.00")
        self._status = QLabel("Not rendered")
        self._stability = QLabel("Evolution compatibility: Unknown")
        self._stability.setToolTip(
            "Informational only. No effect is disabled based on this rating.")
        for widget in (self._render, self._play, self._stop, self._previous):
            transport.addWidget(widget)
        transport.addWidget(self._timeline, 1)
        transport.addWidget(QLabel("Frame"))
        transport.addWidget(self._frame_number)
        transport.addWidget(self._next)
        root.addLayout(transport)
        labels = QHBoxLayout()
        labels.addWidget(self._status, 1)
        labels.addWidget(self._stability)
        labels.addWidget(self._frame_info)
        root.addLayout(labels)

        self._play_timer = QTimer(self)
        self._play_timer.timeout.connect(self._play_tick)
        self._request_timer = QTimer(self)
        self._request_timer.setSingleShot(True)
        self._request_timer.setInterval(0)
        self._request_timer.timeout.connect(self._request_cached_frame)

        self._render.clicked.connect(self._render_clicked)
        self._mode.currentIndexChanged.connect(self._settings_changed)
        self._seed.valueChanged.connect(self._settings_changed)
        self._fps.valueChanged.connect(self._fps_changed)
        self._frames.valueChanged.connect(self._frame_count_changed)
        self._evolution_button.clicked.connect(self._open_evolution_editor)
        self._timeline.valueChanged.connect(self._slider_changed)
        self._frame_number.valueChanged.connect(self._frame_number_changed)
        self._frame_number.editingFinished.connect(self._frame_number.commit)
        self._play.toggled.connect(self._toggle_play)
        self._stop.clicked.connect(self.stop)
        self._previous.clicked.connect(lambda: self._set_frame_index(self._frame_index() - 1))
        self._next.clicked.connect(lambda: self._set_frame_index(self._frame_index() + 1))
        self._worker.frameReady.connect(self._on_frame_ready)
        self._worker.renderFailed.connect(self._on_frame_failed)
        self._render_worker.progress.connect(self._on_render_progress)
        self._render_worker.ready.connect(self._on_render_ready)
        self._render_worker.cancelled.connect(self._on_render_cancelled)
        self._render_worker.failed.connect(self._on_render_failed)
        self._render_worker.done.connect(self._on_render_done)
        self._sync_mode()
        self._sync_timeline_range()
        self._update_timeline_label()

    @property
    def preview_active(self) -> bool:
        return self._active

    def set_active(self, active: bool) -> None:
        active = bool(active)
        if active == self._active:
            return
        self._active = active
        if not active:
            self._stop_playback("")
            self._request_timer.stop()
            self._worker.invalidate()
            if self._rendering:
                self._render_worker.cancel()
            self._refresh_status()
        else:
            self._refresh_status()
            self._request_cached_frame()
        self.previewStateChanged.emit(active)

    def set_document(self, document: Optional[Document]) -> None:
        uid = document.uid if document is not None else None
        fingerprint = document_fingerprint(document) if document is not None else None
        if fingerprint == self._document_fingerprint:
            return
        self._document_uid = uid
        self._document_fingerprint = fingerprint
        self._document = document.snapshot() if document is not None else None
        if self._evolution_editor is not None and self._evolution_editor.isVisible():
            self._evolution_editor.set_document(self._document)
        if self._document is not None and uid != getattr(self, "_last_document_uid", None):
            self._last_document_uid = uid
            self._seed.setValue(self._document.seed)
            video = next((source for source in self._document.sources.values()
                          if isinstance(source, SourceVideo)), None)
            if video is not None:
                self._frames.set_value(max(2, video.frame_count), emit=False)
                self._fps.setValue(video.fps)
        self._refresh_stability()
        self._settings_changed()
        if self._document is None:
            self._status.setText("Not rendered · open a document")

    def _frame_count(self) -> int:
        return self._frames.value()

    def _frame_index(self) -> int:
        return self._frame_number.value() - 1

    def _config(self) -> FrameSequenceConfig:
        return FrameSequenceConfig(
            frames=self._frame_count(), project_seed=self._seed.value(), max_dim=800,
            mode=AnimationMode(self._mode.currentData()), fps=self._fps.value(),
            evolution_rules=(tuple(self._document.evolution_rules)
                             if self._document is not None else ()),
        )

    def _current_key(self) -> Optional[str]:
        if self._document is None:
            return None
        return sequence_cache_key(self._document, self._config())

    def _sync_mode(self) -> None:
        self._evolution_button.setEnabled(self._document is not None)

    def _open_evolution_editor(self) -> None:
        if self._document is None:
            return
        if self._evolution_editor is None:
            self._evolution_editor = EvolutionEditor(self)
            self._evolution_editor.rulesChanged.connect(self._evolution_rules_changed)
        self._evolution_editor.set_document(self._document)
        self._evolution_editor.show()
        self._evolution_editor.raise_()
        self._evolution_editor.activateWindow()

    def _evolution_rules_changed(self, rules) -> None:
        if self._document is None:
            return
        self._document.evolution_rules = list(rules)
        self._settings_changed()
        self.evolutionRulesChanged.emit(tuple(rules))

    def _sync_timeline_range(self) -> None:
        count = self._frame_count()
        self._timeline.setRange(0, min(_SLIDER_STEPS, count - 1))
        self._set_slider_from_index(self._frame_index())

    def _set_slider_from_index(self, index: int) -> None:
        frame_max = self._frame_count() - 1
        slider_max = max(1, self._timeline.maximum())
        self._timeline.blockSignals(True)
        self._timeline.setValue((max(0, min(frame_max, int(index))) * slider_max) // frame_max)
        self._timeline.blockSignals(False)

    def _slider_changed(self, position: int) -> None:
        slider_max = max(1, self._timeline.maximum())
        index = (int(position) * (self._frame_count() - 1) + slider_max // 2) // slider_max
        self._set_frame_index(index)

    def _set_frame_index(self, index: int, from_playback: bool = False) -> None:
        index = max(0, min(self._frame_count() - 1, int(index)))
        self._frame_number.set_value(index + 1, emit=False)
        self._set_slider_from_index(index)
        self._update_timeline_label()
        if not from_playback and self._play.isChecked():
            self._play_anchor_time = time.monotonic()
            self._play_anchor_frame = index
        self._request_cached_frame()

    def _frame_number_changed(self, number: int) -> None:
        self._set_frame_index(int(number) - 1)

    def _settings_changed(self, *_args) -> None:
        self._sync_mode()
        self._sync_timeline_range()
        self._update_timeline_label()
        self._stop_playback("Outdated")
        self._worker.invalidate()
        if self._rendering:
            self._render_worker.cancel()
        self._refresh_status()

    def _fps_changed(self, *_args) -> None:
        self._settings_changed()

    def _frame_count_changed(self, count: int) -> None:
        if self._frame_index() >= count:
            self._frame_number.set_value(count, emit=False)
        self._settings_changed()

    @staticmethod
    def _time_text(seconds: float) -> str:
        minutes = int(seconds // 60)
        return f"{minutes:02d}:{seconds - minutes * 60:05.2f}"

    def _duration_text(self, frame: int, fps: float) -> str:
        try:
            seconds = frame / fps
        except OverflowError:
            return "beyond numeric time range"
        return self._time_text(seconds)

    def _update_timeline_label(self) -> None:
        index, count, fps = self._frame_index(), self._frame_count(), self._fps.value()
        self._frame_info.setText(f"Frame {index + 1} / {count} · "
                                 f"{self._duration_text(index, fps)} / "
                                 f"{self._duration_text(count, fps)}")

    def _render_clicked(self) -> None:
        if self._rendering:
            self._render.setEnabled(False)
            self._render.setText("Cancelling…")
            self._status.setText("Rendering · cancellation requested")
            self._render_worker.cancel()
            return
        if self._document is None:
            self._status.setText("Not rendered · open a document")
            return
        key = self._current_key()
        config = self._config()
        if self._cache is None or self._cache_key != key:
            if self._cache is not None:
                self._cache.cleanup()
            self._cache = DiskPreviewSequenceCache(key, config.frames)
            self._cache_key = key
        if self._cache.ready:
            self._refresh_status()
            self._request_cached_frame()
            return
        self._generation_id += 1
        self._failed_message = None
        self._rendering = True
        self._render.setText("Cancel Preview")
        self._play.setEnabled(False)
        self._status.setText(f"Rendering 0 / {config.frames} frames…")
        self._render_worker.start_generation(
            self._generation_id, self._document.snapshot(), config, self._cache)

    def _refresh_status(self) -> None:
        if self._document is None:
            self._status.setText("Not rendered · open a document")
        elif self._rendering:
            return
        elif self._cache is not None and self._cache_key == self._current_key():
            if self._cache.ready:
                self._status.setText(f"Ready · {self._cache.frames:,} cached frames")
                self._play.setEnabled(True)
            elif self._failed_message:
                self._status.setText(f"Failed · {self._failed_message}")
                self._play.setEnabled(False)
            else:
                self._status.setText("Cancelled · Render Preview to resume")
                self._play.setEnabled(False)
        elif self._cache is not None:
            self._status.setText("Outdated · Render Preview to update")
            self._play.setEnabled(False)
        else:
            self._status.setText("Not rendered · choose Render Preview")
            self._play.setEnabled(False)
        self._render.setEnabled(not self._rendering)
        self._render.setText("Render Preview")

    def _on_render_progress(self, generation_id: int, done: int, total: int) -> None:
        if generation_id == self._generation_id and self._rendering:
            suffix = " · Outdated" if self._cache_key != self._current_key() else ""
            self._status.setText(f"Rendering {int(done):,} / {int(total):,} frames…{suffix}")

    def _on_render_ready(self, generation_id: int, key: str) -> None:
        if (generation_id != self._generation_id or self._cache is None
                or key != self._cache_key):
            return
        if key == self._current_key():
            self._play.setEnabled(True)
            self._status.setText(f"Ready · {self._cache.frames:,} cached frames")
            self._request_cached_frame()
        else:
            self._play.setEnabled(False)
            self._status.setText("Outdated · Render Preview to update")

    def _on_render_cancelled(self, generation_id: int, key: str) -> None:
        if generation_id == self._generation_id and key == self._cache_key:
            self._status.setText("Cancelled · Render Preview to resume")

    def _on_render_failed(self, generation_id: int, key: str, message: str) -> None:
        if generation_id == self._generation_id and key == self._cache_key:
            self._failed_message = message
            self._status.setText(f"Failed · {message}")
            self._play.setEnabled(False)

    def _on_render_done(self, generation_id: int) -> None:
        if generation_id != self._generation_id:
            return
        self._rendering = False
        self._render.setEnabled(True)
        self._render.setText("Render Preview")
        if self._cache is not None and self._cache_key == self._current_key() and self._cache.ready:
            self._play.setEnabled(True)
        self._refresh_status()

    def _request_cached_frame(self) -> None:
        if not self._active or self._document is None:
            return
        if self._cache is None or self._cache_key != self._current_key():
            self._refresh_status()
            return
        index = self._frame_index()
        if not self._cache.has(index):
            if self._rendering:
                self._status.setText(f"Rendering · frame {index + 1} is not ready yet")
            else:
                self._refresh_status()
            return
        self._latest_request_id = self._worker.submit(self._cache, index)

    def _on_frame_ready(self, image: QImage, request_id: int, index: int,
                        decoded_ok: bool) -> None:
        if (not self._active or request_id != self._latest_request_id
                or index != self._frame_index() or self._cache is None
                or self._cache_key != self._current_key()):
            return
        if not self._play.isChecked():
            self._status.setText("Paused · cached preview" if self._paused
                                 else f"Ready · frame {index + 1} / {self._frame_count()}")
        self.frameReady.emit(image, decoded_ok)

    def _on_frame_failed(self, request_id: int, index: int, message: str) -> None:
        if self._active and request_id == self._latest_request_id and index == self._frame_index():
            self._status.setText(f"Failed to read cached frame {index + 1}: {message}")

    def _toggle_play(self, playing: bool) -> None:
        if not playing:
            self._play_timer.stop()
            self._play.setText("▶ Play")
            self._paused = self._playback_started
            if self._cache is not None and self._cache.ready and self._cache_key == self._current_key():
                self._status.setText("Paused · cached preview" if self._paused
                                     else f"Ready · frame {self._frame_index() + 1} / {self._frame_count()}")
            else:
                self._refresh_status()
            return
        if (not self._active or self._cache is None or not self._cache.ready
                or self._cache_key != self._current_key()):
            self._play.setChecked(False)
            self._refresh_status()
            return
        self._play_anchor_frame = self._frame_index()
        self._play_anchor_time = time.monotonic()
        self._playback_started = True
        self._paused = False
        self._play.setText("⏸ Pause")
        self._status.setText("Playing cached preview")
        self._request_cached_frame()
        self._play_timer.start(max(1, round(1000 / self._fps.value())))

    def _play_tick(self) -> None:
        if not self._play.isChecked():
            return
        elapsed = max(0.0, time.monotonic() - self._play_anchor_time)
        target = (self._play_anchor_frame + int(elapsed * self._fps.value())) % self._frame_count()
        if target != self._frame_index():
            self._set_frame_index(target, from_playback=True)
            self._status.setText("Playing cached preview")

    def _stop_playback(self, status: str) -> None:
        self._play_timer.stop()
        self._play.blockSignals(True)
        self._play.setChecked(False)
        self._play.blockSignals(False)
        self._play.setText("▶ Play")
        self._playback_started = False
        self._paused = False
        if status:
            self._status.setText(status)

    def stop(self) -> None:
        self._stop_playback("")
        self._set_frame_index(0)
        if self._cache is not None and self._cache.ready and self._cache_key == self._current_key():
            self._status.setText("Ready · stopped at frame 1")
        else:
            self._refresh_status()

    def _refresh_stability(self) -> None:
        if self._document is None:
            self._stability.setText("Evolution compatibility: Unknown")
            return
        entries = []
        for layer in self._document.layers:
            for op in layer.ops:
                if op.enabled:
                    entries.append((op.type_id, *_STABILITY.get(
                        op.type_id, ("Unknown", "No temporal assessment available."))))
        if not entries:
            self._stability.setText("Evolution compatibility: Unknown · no active effects")
            return
        worst = max((level for _type, level, _tip in entries), key=lambda x: _LEVEL[x])
        unknown = [type_id for type_id, level, _tip in entries if level == "Unknown"]
        text = f"Evolution compatibility: {worst}"
        if unknown:
            text += " · Unknown: " + ", ".join(unknown)
        self._stability.setText(text)
        self._stability.setToolTip("\n".join(
            f"{type_id}: {level} — {tip}" for type_id, level, tip in entries))

    def shutdown(self) -> None:
        self._play_timer.stop()
        self._request_timer.stop()
        self._worker.invalidate()
        self._render_worker.cancel()

    def cleanup_cache(self) -> None:
        if self._cache is not None:
            self._cache.cleanup()
            self._cache = None
            self._cache_key = None
