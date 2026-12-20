"""Independent settings dialog for animation asset export."""
from __future__ import annotations

import os

from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QSpinBox,
    QVBoxLayout,
)

from ..engine.animation import AnimationMode
from ..engine.document import Document
from ..engine.video import SourceVideo
from .gif_dialog import _numeric_params
from ..io.animation_export import available_video_codecs
from .large_integer import LargeIntegerField


class AnimationExportDialog(QDialog):
    def __init__(self, document: Document, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Export Animation")
        self.setMinimumWidth(500)
        self._document = document
        self._params = _numeric_params(document)

        root = QVBoxLayout(self)
        form = QFormLayout()
        root.addLayout(form)
        self._format = QComboBox()
        self._format.addItem("GIF", "gif")
        self._format.addItem("PNG Sequence", "png")
        self._format.addItem("MP4", "mp4")
        form.addRow("Format", self._format)

        self._mode = QComboBox()
        self._mode.addItem("Static", AnimationMode.STATIC)
        self._mode.addItem("Random", AnimationMode.RANDOM)
        self._mode.addItem("Evolution", AnimationMode.EVOLUTION)
        self._mode.setCurrentIndex(self._mode.findData(AnimationMode.RANDOM))
        form.addRow("Mode", self._mode)
        self._frames = LargeIntegerField(24, 2)
        self._fps = QDoubleSpinBox()
        self._fps.setRange(0.001, 1_000_000.0)
        self._fps.setDecimals(3)
        self._fps.setValue(24.0)
        self._fps.setSingleStep(1.0)
        self._seed = QSpinBox()
        self._seed.setRange(-2_147_483_648, 2_147_483_647)
        self._seed.setValue(document.seed)
        form.addRow("Frame Count", self._frames)
        form.addRow("FPS", self._fps)
        form.addRow("Base Seed", self._seed)
        self._evolution_note = QLabel("Evolution uses the rules saved in the project. "
                                      "Configure them with Evolution Editor in the preview panel.")
        self._evolution_note.setWordWrap(True)
        form.addRow("Evolution rules", self._evolution_note)
        self._duration = QLabel()
        form.addRow("Estimated duration", self._duration)

        self._scale = QComboBox()
        self._scale.addItem("Native", None)
        self._scale.addItem("1080 px max", 1080)
        self._scale.addItem("720 px max", 720)
        self._scale.addItem("480 px max", 480)
        form.addRow("Output size", self._scale)

        self._loop = QComboBox()
        for label, value in (("Loop forever", "forever"), ("Play once", "once"),
                             ("Ping-pong", "pingpong")):
            self._loop.addItem(label, value)
        form.addRow("GIF playback", self._loop)
        self._dither = QCheckBox("Dither GIF palette")
        self._dither.setChecked(True)
        form.addRow("GIF palette", self._dither)

        self._metadata = QCheckBox("Write optional animation.json metadata")
        self._metadata.setChecked(True)
        form.addRow("PNG metadata", self._metadata)
        self._folder = QLineEdit("hexglitcher_sequence")
        self._folder.setMaxLength(80)
        form.addRow("Sequence folder", self._folder)

        self._codec = QComboBox()
        # Expose software encoders in the settings UI. Hardware encoders need
        # device-specific tests; keeping them out avoids a blocking probe in
        # dialog construction and guarantees a software fallback is selectable.
        self._codecs = tuple(codec for codec in available_video_codecs(runtime_check=False)
                             if codec in ("libx264", "libx265", "mpeg4"))
        for codec in self._codecs:
            label = {"libx264": "H.264 (libx264)", "libx265": "H.265 (libx265)",
                     "mpeg4": "MPEG-4", "h264_nvenc": "H.264 (NVENC)",
                     "hevc_nvenc": "H.265 (NVENC)", "h264_qsv": "H.264 (Quick Sync)",
                     "hevc_qsv": "H.265 (Quick Sync)", "h264_amf": "H.264 (AMF)"}.get(codec, codec)
            self._codec.addItem(label, codec)
        if not self._codecs:
            self._codec.addItem("No usable FFmpeg encoder found", None)
        form.addRow("MP4 codec", self._codec)
        self._quality = QSpinBox()
        self._quality.setRange(0, 51)
        self._quality.setValue(20)
        self._quality.setToolTip("CRF quality for H.264/H.265; lower values mean higher quality.")
        form.addRow("MP4 quality (CRF)", self._quality)

        self._sweep_enabled = QCheckBox("Sweep a parameter across the sequence")
        self._sweep_param = QComboBox()
        for label, *_rest in self._params:
            self._sweep_param.addItem(label)
        form.addRow("Legacy parameter sweep", self._sweep_enabled)
        form.addRow("Sweep parameter", self._sweep_param)
        self._sweep_start = QDoubleSpinBox()
        self._sweep_end = QDoubleSpinBox()
        self._sweep_start.setDecimals(3)
        self._sweep_end.setDecimals(3)
        form.addRow("Sweep from", self._sweep_start)
        form.addRow("Sweep to", self._sweep_end)
        self._sweep_enabled.setEnabled(bool(self._params))

        self._warning = QLabel(
            "GIF stores frame delays in 1/100-second units; maximum exact rate is 50 FPS. "
            "Effects marked Limited or Unknown may change abruptly between frames.")
        self._warning.setWordWrap(True)
        root.addWidget(self._warning)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok |
                                   QDialogButtonBox.StandardButton.Cancel)
        self._ok = buttons.button(QDialogButtonBox.StandardButton.Ok)
        buttons.accepted.connect(self._accept_if_valid)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)

        video = next((source for source in document.sources.values()
                      if isinstance(source, SourceVideo)), None)
        if video is not None:
            self._frames.set_value(max(2, video.frame_count), emit=False)
            self._fps.setValue(video.fps)
            self._mode.setCurrentIndex(self._mode.findData(AnimationMode.STATIC))
        self._format.currentIndexChanged.connect(self._sync_format)
        self._mode.currentIndexChanged.connect(self._sync_mode)
        self._frames.valueChanged.connect(self._update_duration)
        self._fps.valueChanged.connect(self._update_duration)
        self._sweep_enabled.toggled.connect(self._sync_sweep)
        self._sweep_param.currentIndexChanged.connect(self._sync_sweep_param)
        if self._params:
            self._sync_sweep_param(0)
        self._sync_format()
        self._sync_mode()
        self._sync_sweep()
        self._update_duration()

    def _sync_format(self, *_args) -> None:
        fmt = self._format.currentData()
        is_gif, is_png, is_mp4 = fmt == "gif", fmt == "png", fmt == "mp4"
        for widget in (self._loop, self._dither):
            self._row_visible(widget, is_gif)
        for widget in (self._metadata, self._folder):
            self._row_visible(widget, is_png)
        for widget in (self._codec, self._quality):
            self._row_visible(widget, is_mp4)
        self._row_visible(self._sweep_enabled, is_gif)
        self._sync_sweep()
        if is_png:
            self._scale.setCurrentIndex(0)
        elif is_gif and self._scale.currentData() is None:
            self._scale.setCurrentIndex(3)
        elif is_mp4 and self._scale.currentData() is None:
            self._scale.setCurrentIndex(1)
        self._warning.setVisible(is_gif or is_mp4)

    def _row_visible(self, widget, visible: bool) -> None:
        self.layout().itemAt(0).layout().setRowVisible(widget, visible)

    def _sync_mode(self, *_args) -> None:
        self._row_visible(self._evolution_note,
                          self._mode.currentData() == AnimationMode.EVOLUTION.value)

    def _sync_sweep(self, *_args) -> None:
        enabled = (self._format.currentData() == "gif" and self._sweep_enabled.isChecked()
                   and bool(self._params))
        for widget in (self._sweep_param, self._sweep_start, self._sweep_end):
            self._row_visible(widget, enabled)

    def _sync_sweep_param(self, index: int) -> None:
        if not self._params or index < 0:
            return
        spec = self._params[index][4]
        for spin in (self._sweep_start, self._sweep_end):
            spin.setDecimals(0 if spec.kind in ("int", "seed") else 3)
            spin.setRange(float(spec.min), float(spec.max))
            spin.setSingleStep(float(spec.step or 1))
        self._sweep_start.setValue(float(spec.min))
        self._sweep_end.setValue(float(spec.max))

    def _update_duration(self, *_args) -> None:
        seconds = self._frames.value() / self._fps.value()
        self._duration.setText(f"{seconds:.3f} s")

    def _accept_if_valid(self) -> None:
        if self._format.currentData() == "gif" and self._fps.value() > 50:
            QMessageBox.warning(self, "GIF frame rate",
                                "GIF timing is stored in centiseconds. Select 50 FPS or lower.")
            return
        if self._format.currentData() == "mp4" and not self._codecs:
            QMessageBox.warning(self, "FFmpeg unavailable",
                                "A usable FFmpeg video encoder is not available on PATH.")
            return
        folder = self._folder.text().strip()
        if self._format.currentData() == "png" and (
                not folder or folder in (".", "..") or os.path.basename(folder) != folder):
            QMessageBox.warning(self, "Sequence folder", "Enter a simple folder name.")
            return
        self.accept()

    def options(self) -> dict:
        fmt = self._format.currentData()
        options = {
            "frames": self._frames.value(),
            "fps": self._fps.value(),
            "mode": AnimationMode(self._mode.currentData()),
            "project_seed": self._seed.value(),
            "max_dim": self._scale.currentData(),
            "sweep": None,
        }
        if fmt == "gif":
            options.update(loop=self._loop.currentData(), dither=self._dither.isChecked())
            if self._sweep_enabled.isChecked() and self._params:
                _label, layer_index, op_uid, key, _spec = self._params[self._sweep_param.currentIndex()]
                options["sweep"] = {
                    "layer": layer_index, "op_uid": op_uid, "param": key,
                    "start": self._sweep_start.value(), "end": self._sweep_end.value(),
                }
        elif fmt == "png":
            options.update(metadata=self._metadata.isChecked(), folder=self._folder.text().strip())
        else:
            options.update(codec=self._codec.currentData(), quality=self._quality.value())
            if self._document.is_video():
                source = next((s for s in self._document.sources.values()
                               if isinstance(s, SourceVideo)), None)
                options["audio_from"] = source.path if source else None
        return options

    def format(self) -> str:
        return str(self._format.currentData())

    def sequence_folder(self) -> str:
        return self._folder.text().strip()
