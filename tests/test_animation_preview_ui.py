"""Optional Qt tests for inline rendering and cache-only animation playback."""
import io
from threading import Event

import numpy as np
import pytest
from PIL import Image

pytest.importorskip("PySide6")
from PySide6.QtCore import QObject, QSettings, Signal
from PySide6.QtGui import QGuiApplication, QImage
from PySide6.QtWidgets import QToolBar

from hexglitcher.engine.animation import (
    AnimationMode, DiskPreviewSequenceCache, FrameSequence, FrameSequenceConfig,
    sequence_cache_key,
)
from hexglitcher.engine.document import Document
from hexglitcher.engine.animation_rules import AnimationRule
from hexglitcher.engine.layer import SourceImage
from hexglitcher.engine.operation import Operation
from hexglitcher.ops import register_builtin_ops
from hexglitcher.render.worker import ndarray_to_qimage
from hexglitcher.render.animation_sequence_worker import AnimationSequenceWorker
from hexglitcher.ui.animation_preview import AnimationPreviewPanel
from hexglitcher.ui.evolution_editor import EvolutionEditor
import hexglitcher.ui.evolution_editor as evolution_editor_module
from hexglitcher.ui.animation_export_dialog import AnimationExportDialog
from hexglitcher.ui.main_window import MainWindow

register_builtin_ops()


class FakeCacheReader(QObject):
    frameReady = Signal(object, object, object, bool)
    renderFailed = Signal(object, object, str)

    def __init__(self):
        super().__init__()
        self.request_id = 0
        self.requests = []

    def submit(self, cache, index):
        self.request_id += 1
        self.requests.append((cache, index, self.request_id))
        cached = cache.get(index)
        if cached is not None:
            rgba, decoded_ok = cached
            self.frameReady.emit(ndarray_to_qimage(rgba), self.request_id, index, decoded_ok)
        return self.request_id

    def invalidate(self):
        self.request_id += 1
        return self.request_id


class FakeSequenceRenderer(QObject):
    progress = Signal(object, object, object)
    ready = Signal(object, str)
    cancelled = Signal(object, str)
    failed = Signal(object, str, str)
    done = Signal(object)

    def __init__(self):
        super().__init__()
        self.jobs = []
        self.cancelled_ids = []
        self.frames_generated = 0

    def start_generation(self, generation_id, document, config, cache):
        self.jobs.append((generation_id, document, config, cache))
        try:
            sequence = FrameSequence(document, config)
            for index in range(config.frames):
                rgba = sequence.frame(index)
                self.frames_generated += 1
                cache.put(index, rgba, sequence.last_decoded_ok)
                self.progress.emit(generation_id, index + 1, config.frames)
            cache.mark_ready()
            self.ready.emit(generation_id, cache.key)
        except Exception as exc:  # noqa: BLE001
            self.failed.emit(generation_id, cache.key, str(exc))
        finally:
            self.done.emit(generation_id)

    def cancel(self):
        if self.jobs:
            self.cancelled_ids.append(self.jobs[-1][0])


def _document():
    y, x = np.mgrid[:32, :32]
    pixels = np.stack((x * 7, y * 7, (x + y) * 3), axis=-1).astype(np.uint8)
    stream = io.BytesIO()
    Image.fromarray(pixels).save(stream, format="PNG")
    doc = Document.from_source(SourceImage(stream.getvalue(), ".png"))
    layer = doc.duplicate_layer(0)
    layer.ops = [Operation("pixel.noise", {"amount": 30, "seed": 2})]
    return doc


def _panel(qtbot):
    reader = FakeCacheReader()
    renderer = FakeSequenceRenderer()
    panel = AnimationPreviewPanel(reader, renderer)
    qtbot.addWidget(panel)
    panel.set_document(_document())
    panel.show()
    panel.set_active(True)
    return panel, reader, renderer


def test_preview_modes_render_once_and_play_reads_cache_only(qtbot):
    panel, reader, renderer = _panel(qtbot)
    assert panel._status.text().startswith("Not rendered")
    assert renderer.jobs == [] and reader.requests == []
    assert panel._config().mode is AnimationMode.STATIC

    panel._render.click()
    assert renderer.jobs[-1][2].mode is AnimationMode.STATIC
    assert panel._status.text().startswith("Ready")
    assert panel._play.isEnabled()

    panel._play.setChecked(True)
    qtbot.wait(80)
    assert reader.requests
    generation_count = renderer.frames_generated
    panel._play.setChecked(False)
    paused_index = panel._frame_index()
    panel._play.setChecked(True)
    qtbot.wait(40)
    assert renderer.frames_generated == generation_count
    assert panel._cache.ready
    assert panel._frame_index() >= paused_index
    panel._play.setChecked(False)

    panel._set_frame_index(5)
    assert reader.requests[-1][1] == 5
    assert renderer.frames_generated == generation_count
    cache = panel._cache
    panel.stop()
    assert panel._frame_index() == 0
    assert panel._cache is cache and cache.ready


def test_modes_and_pixel_settings_invalidate_and_rerender(qtbot):
    panel, reader, renderer = _panel(qtbot)
    assert panel._evolution_button.text() == "Evolution Editor"
    assert not hasattr(panel, "_speed")
    for mode in (AnimationMode.STATIC, AnimationMode.RANDOM, AnimationMode.EVOLUTION):
        panel._mode.setCurrentIndex(panel._mode.findData(mode))
        assert panel._status.text().startswith("Not rendered") or panel._status.text().startswith("Outdated")
        panel._render.click()
        assert renderer.jobs[-1][2].mode is mode
        assert panel._cache.ready
    panel._seed.setValue(1234)
    panel._fps.setValue(24)
    panel._frames.set_value(40)
    panel._frame_number.set_value(8)
    assert panel._config().mode is AnimationMode.EVOLUTION
    assert panel._config().project_seed == 1234
    assert panel._config().fps == 24 and panel._config().frames == 40
    assert panel._frame_index() == 7
    assert not panel._play.isEnabled()


def test_evolution_rule_edit_updates_sequence_config_and_invalidates_preview(qtbot):
    panel, _reader, renderer = _panel(qtbot)
    op = panel._document.layers[1].ops[0]
    changed = []
    panel.evolutionRulesChanged.connect(changed.append)
    panel._evolution_rules_changed((AnimationRule(
        op.uid, "amount", 10, 120, speed=2.5, behavior="loop",
        curve="sine", phase=0.25),))
    assert panel._config().evolution_rules[0].speed == 2.5
    assert panel._config().evolution_rules[0].phase == 0.25
    assert len(changed) == 1
    assert renderer.jobs == []


def test_evolution_editor_lists_each_effect_instance_and_parameter(qtbot):
    doc = _document()
    first, second = Operation("pixel.sort"), Operation("pixel.sort")
    doc.layers[1].ops = [first, second]
    editor = EvolutionEditor()
    qtbot.addWidget(editor)
    editor.set_document(doc)
    assert editor._tree.topLevelItemCount() == 2
    selections = []
    for top_index, parameter in ((0, "low"), (1, "high")):
        parent = editor._tree.topLevelItem(top_index)
        selected = next(parent.child(i) for i in range(parent.childCount())
                        if parameter in str(parent.child(i).data(0, 256)))
        editor._tree.setCurrentItem(selected)
        editor._add.click()
        selections.append(editor.rules[-1])
    assert len(editor.rules) == 2
    assert editor.rules[0].operation_uid == first.uid
    assert editor.rules[1].operation_uid == second.uid
    original_second = editor.rules[1]
    editor._replace(0, speed=12.5, phase=0.37)
    assert editor.rules[0].speed == 12.5 and editor.rules[0].phase == 0.37
    assert editor.rules[1] == original_second
    speed = editor._line(0.0, nonnegative=True)
    validator = speed.validator()
    for value in ("0.1", "0.25", "0.5", "1.0", "1.25", "2.75", "100.5", "1e300"):
        state, _text, _position = validator.validate(value, len(value))
        assert state == validator.State.Acceptable, value
    for value in ("nan", "inf", "-inf"):
        state, _text, _position = validator.validate(value, len(value))
        assert state == validator.State.Invalid, value
    speed.setText("0.25")
    editor._line_changed(0, "speed", speed)
    assert editor.rules[0].speed == 0.25


def test_animation_preview_panel_hides_and_restores_workspace(qtbot):
    window = MainWindow()
    qtbot.addWidget(window)
    window._install_document(_document())
    window.show()
    qtbot.wait(50)
    panel = window.animation_panel
    assert not panel.isVisible()
    canvas_height = window.canvas.height()
    original_settings = (panel._mode.currentData(), panel._seed.value(),
                         panel._fps.value(), panel._frames.value())

    window._a_animation.setChecked(True)
    qtbot.wait(50)
    assert panel.isVisible()
    visible_height = window.canvas.height()
    assert visible_height < canvas_height
    window._a_animation.setChecked(False)
    qtbot.wait(50)
    assert not panel.isVisible()
    assert window.canvas.height() >= visible_height
    assert (panel._mode.currentData(), panel._seed.value(),
            panel._fps.value(), panel._frames.value()) == original_settings
    window.close()


def test_evolution_editor_default_size_and_saved_geometry_are_screen_safe(
        qtbot, tmp_path, monkeypatch):
    settings = QSettings(str(tmp_path / "editor.ini"), QSettings.Format.IniFormat)
    monkeypatch.setattr(evolution_editor_module, "_geometry_settings", lambda: settings)
    available = QGuiApplication.primaryScreen().availableGeometry()
    editor = EvolutionEditor()
    qtbot.addWidget(editor)
    editor.show()
    qtbot.wait(30)
    assert editor.width() >= min(1400, available.width() - 16)
    editor.setGeometry(available.left() + 2, available.top() + 2,
                       min(1500, available.width() - 4),
                       min(540, available.height() - 40))
    qtbot.wait(30)
    editor._save_geometry()
    expected_size = editor.size()
    editor.close()

    restored = EvolutionEditor()
    qtbot.addWidget(restored)
    restored.show()
    qtbot.wait(30)
    assert restored.size() == expected_size
    assert available.contains(restored.frameGeometry())

    restored.move(available.right() + 500, available.bottom() + 500)
    restored._save_geometry()
    restored.close()
    clamped = EvolutionEditor()
    qtbot.addWidget(clamped)
    clamped.show()
    qtbot.wait(30)
    assert available.contains(clamped.frameGeometry())
    clamped.close()


def test_preview_large_frame_count_and_slider_do_not_render_on_scrub(qtbot):
    panel, reader, renderer = _panel(qtbot)
    panel._frames.set_value(1_000_001)
    panel._timeline.setValue(panel._timeline.maximum())
    assert panel._frame_index() == 1_000_000
    panel._frame_number.set_value(900_001)
    assert panel._frame_index() == 900_000
    panel._frames.set_value(2**80)
    panel._frame_number.set_value(2**80)
    assert panel._frame_index() == 2**80 - 1
    assert panel._config().frames == 2**80
    assert renderer.jobs == [] and reader.requests == []
    assert panel._status.text().startswith("Outdated") or panel._status.text().startswith("Not rendered")


def test_export_dialog_settings_are_independent_and_large(qtbot):
    doc = _document()
    reader, renderer = FakeCacheReader(), FakeSequenceRenderer()
    preview = AnimationPreviewPanel(reader, renderer)
    export = AnimationExportDialog(doc)
    qtbot.addWidget(preview)
    qtbot.addWidget(export)
    preview._frames.set_value(900_001)
    preview._fps.setValue(59.94)
    preview._seed.setValue(1234)
    preview._mode.setCurrentIndex(preview._mode.findData(AnimationMode.EVOLUTION))
    options = export.options()
    assert options["frames"] == 24
    assert options["fps"] == 24.0
    assert options["project_seed"] == doc.seed
    assert options["mode"] is AnimationMode.RANDOM
    assert "evolution_speed" not in options
    export._frames.set_value(2**80)
    assert export.options()["frames"] == 2**80
    assert {export._format.itemData(i) for i in range(export._format.count())} == {
        "gif", "png", "mp4",
    }
    export._format.setCurrentIndex(export._format.findData("mp4"))
    export._mode.setCurrentIndex(export._mode.findData(AnimationMode.EVOLUTION))
    assert export.format() == "mp4"
    assert export.options()["mode"] is AnimationMode.EVOLUTION


def test_main_window_render_preview_runs_background_then_cached_playback(qtbot):
    window = MainWindow()
    qtbot.addWidget(window)
    window._install_document(_document())
    window.show()
    assert window.centralWidget().layout().itemAt(0).widget() is window.canvas
    assert window.centralWidget().layout().itemAt(1).widget() is window.animation_panel
    assert window._a_gif.text() == "Export Animation…"
    assert not hasattr(window, "_a_expvid")
    assert not hasattr(window, "export_video_action")
    assert all(action.text() != "Export Video"
               for toolbar in window.findChildren(QToolBar)
               for action in toolbar.actions())
    assert not hasattr(window, "_transport")
    assert all(toolbar.windowTitle() != "Transport"
               for toolbar in window.findChildren(QToolBar))
    assert window.animation_panel._play is not None
    assert window.animation_panel._timeline is not None
    window._a_animation.setChecked(True)
    assert window.animation_panel._status.text().startswith("Not rendered")
    window.animation_panel._render.click()
    qtbot.wait(3000)
    assert window.animation_panel._status.text().startswith("Ready"), (
        window.animation_panel._status.text(), window.animation_panel._rendering,
        window.animation_panel._cache, window.animation_panel._cache_key)
    assert window.canvas._has_image
    generated = window.animation_panel._cache.frames
    window.animation_panel._play.setChecked(True)
    qtbot.wait(100)
    assert window.animation_panel._cache.ready
    assert window.animation_panel._cache.frames == generated
    assert window._a_animation.isChecked()
    window.close()


def test_stale_preview_frame_is_not_shown(qtbot):
    reader, renderer = FakeCacheReader(), FakeSequenceRenderer()
    panel = AnimationPreviewPanel(reader, renderer)
    qtbot.addWidget(panel)
    panel.set_document(_document())
    cache = DiskPreviewSequenceCache(panel._current_key(), 3)
    cache.put(0, np.zeros((2, 2, 4), dtype=np.uint8), True)
    cache.put(1, np.ones((2, 2, 4), dtype=np.uint8), True)
    panel._cache, panel._cache_key = cache, cache.key
    panel.set_active(True)
    shown = []
    panel.frameReady.connect(lambda image, ok: shown.append((image, ok)))
    old_id = reader.requests[-1][2]
    panel._set_frame_index(1)
    newer_id = reader.requests[-1][2]
    image = QImage(2, 2, QImage.Format.Format_RGBA8888)
    image.fill(0xFFFF0000)
    reader.frameReady.emit(image, old_id, 0, True)
    assert shown == []
    reader.frameReady.emit(image, newer_id, 1, True)
    assert len(shown) == 1 and shown[0][0] is image and shown[0][1] is True
    cache.cleanup()


def test_sequence_worker_resumes_cached_frames_and_cancels(tmp_path, monkeypatch):
    doc = _document()
    config = FrameSequenceConfig(frames=6, project_seed=44, mode=AnimationMode.RANDOM,
                                 max_dim=24)
    cache = DiskPreviewSequenceCache(sequence_cache_key(doc, config), config.frames,
                                     parent_dir=str(tmp_path))
    expected = FrameSequence(doc, config)
    cache.put(0, expected.frame(0), True)
    worker = AnimationSequenceWorker()
    calls = []
    original = FrameSequence.frame

    def counted(sequence, index, cancel_event=None):
        calls.append(index)
        return original(sequence, index, cancel_event)

    monkeypatch.setattr(FrameSequence, "frame", counted)
    event = Event()
    worker._job = (1, doc, config, cache, event)
    worker._cancel_event = event
    ready = []
    worker.ready.connect(lambda *args: ready.append(args))
    worker._process()
    assert ready == [(1, cache.key)]
    assert cache.ready
    assert calls == list(range(1, config.frames))  # frame zero was reused from disk
    for index in range(config.frames):
        actual, _ok = cache.get(index)
        assert np.array_equal(actual, expected.frame(index))
    cache.cleanup()

    cancelled_cache = DiskPreviewSequenceCache("cancelled", 10,
                                              parent_dir=str(tmp_path))
    cancel_worker = AnimationSequenceWorker()
    cancel_event = Event()
    cancel_event.set()
    cancel_worker._job = (2, doc, config, cancelled_cache, cancel_event)
    cancel_worker._cancel_event = cancel_event
    cancelled = []
    cancel_worker.cancelled.connect(lambda *args: cancelled.append(args))
    cancel_worker._process()
    assert cancelled == [(2, cancelled_cache.key)]
    assert not cancelled_cache.ready
    cancelled_cache.cleanup()
