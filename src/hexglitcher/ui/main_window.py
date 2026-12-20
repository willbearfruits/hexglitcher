"""The main window: docks, toolbar, the debounced render controller, undo, I/O."""
from __future__ import annotations

import copy
import os
from typing import Optional

from PySide6.QtCore import Qt, QThread, QTimer
from PySide6.QtGui import QAction, QImage, QKeySequence
from PySide6.QtWidgets import (
    QDockWidget,
    QFileDialog,
    QInputDialog,
    QLabel,
    QMainWindow,
    QMenu,
    QMessageBox,
    QProgressDialog,
    QSplitter,
    QToolButton,
    QWidget,
    QVBoxLayout,
)

from ..engine.document import Document
from ..engine.layer import SourceImage
from ..ops import register_builtin_ops
from ..render.worker import RenderWorker, ndarray_to_qimage
from ..render.animation_preview_worker import AnimationPreviewWorker
from ..render.animation_sequence_worker import AnimationSequenceWorker
from ..render.animation_export_worker import AnimationExportWorker
from .animation_preview import AnimationPreviewPanel
from .animation_export_dialog import AnimationExportDialog
from .canvas import CanvasView
from .layers_panel import LayersPanel
from .params_panel import ParamsPanel
from .stack_panel import StackPanel

_OPEN_FILTER = (
    "Media (*.jpg *.jpeg *.png *.bmp *.gif *.tif *.tiff *.webp "
    "*.mp4 *.mov *.avi *.mkv *.webm *.glitch);;All files (*)"
)


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        register_builtin_ops()
        self.setWindowTitle("HexGlitcher v3")
        self.resize(1320, 840)
        self.setAcceptDrops(True)

        self.doc: Optional[Document] = None
        self._last_shown = 0
        self._undo: list = []
        self._redo: list = []
        self._export_thread: Optional[QThread] = None
        self._export_worker: Optional[AnimationExportWorker] = None
        self._export_progress: Optional[QProgressDialog] = None

        self._setup_worker()
        self._build_central()
        self._build_docks()
        self._build_actions()
        self._build_status()
        self._setup_timers()
        self._update_actions_enabled()

    # ── worker thread ──────────────────────────────────────────────────────
    def _setup_worker(self) -> None:
        self._thread = QThread(self)
        self._worker = RenderWorker()
        self._worker.moveToThread(self._thread)
        self._worker.previewReady.connect(self._on_preview)
        self._worker.renderFailed.connect(self._on_failed)
        self._thread.start()

        self._animation_thread = QThread(self)
        self._animation_worker = AnimationPreviewWorker()
        self._animation_worker.moveToThread(self._animation_thread)
        self._animation_thread.finished.connect(self._animation_worker.deleteLater)
        self._animation_thread.start()

        self._animation_render_thread = QThread(self)
        self._animation_render_worker = AnimationSequenceWorker()
        self._animation_render_worker.moveToThread(self._animation_render_thread)
        self._animation_render_thread.finished.connect(self._animation_render_worker.deleteLater)
        self._animation_render_thread.start()

    # ── layout ─────────────────────────────────────────────────────────────
    def _build_central(self) -> None:
        host = QWidget(self)
        layout = QVBoxLayout(host)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.canvas = CanvasView()
        self.animation_panel = AnimationPreviewPanel(
            self._animation_worker, self._animation_render_worker, host)
        self.animation_panel.frameReady.connect(self._on_animation_frame)
        self.animation_panel.evolutionRulesChanged.connect(self._on_evolution_rules_changed)
        layout.addWidget(self.canvas, 1)
        layout.addWidget(self.animation_panel)
        self.animation_panel.hide()
        self.setCentralWidget(host)

    def _build_docks(self) -> None:
        self.layers = LayersPanel()
        left = QDockWidget("Layers", self)
        left.setWidget(self.layers)
        left.setFeatures(QDockWidget.DockWidgetFeature.DockWidgetMovable |
                         QDockWidget.DockWidgetFeature.DockWidgetFloatable)
        self.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea, left)

        self.stack = StackPanel()
        self.params = ParamsPanel()
        right_split = QSplitter(Qt.Orientation.Vertical)
        right_split.addWidget(self.stack)
        right_split.addWidget(self.params)
        right_split.setSizes([300, 460])
        right_host = QWidget()
        rl = QVBoxLayout(right_host)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.addWidget(right_split)
        right = QDockWidget("Effects", self)
        right.setWidget(right_host)
        right.setFeatures(QDockWidget.DockWidgetFeature.DockWidgetMovable |
                          QDockWidget.DockWidgetFeature.DockWidgetFloatable)
        self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, right)
        self.resizeDocks([left, right], [250, 320], Qt.Orientation.Horizontal)

        # wiring
        self.layers.layerSelected.connect(self._on_layer_selected)
        self.layers.changed.connect(lambda: self._schedule())
        self.layers.committed.connect(self._on_committed)
        self.stack.opSelected.connect(self.params.set_operation)
        self.stack.changed.connect(lambda: self._schedule())
        self.stack.committed.connect(self._on_committed)
        self.params.changed.connect(lambda: self._schedule())
        self.params.committed.connect(self._on_committed)

    def _build_actions(self) -> None:
        tb = self.addToolBar("Main")
        tb.setMovable(False)

        def act(text, slot, shortcut=None, tip=""):
            a = QAction(text, self)
            if shortcut:
                a.setShortcut(QKeySequence(shortcut))
            a.triggered.connect(slot)
            a.setToolTip(tip or text)
            tb.addAction(a)
            return a

        self._a_open = act("Open", self.open_image, "Ctrl+O", "Open an image")
        self._a_export = act("Export", self.export_image, "Ctrl+E", "Export the result image")
        self._a_gif = act("Export Animation…", self.export_animation_action, None,
                          "Export GIF, PNG Sequence, or MP4")
        self._a_animation = QAction("Animation Preview", self)
        self._a_animation.setCheckable(True)
        self._a_animation.setToolTip("Show generated animation frames in the main canvas")
        self._a_animation.toggled.connect(self._set_animation_preview)
        tb.addAction(self._a_animation)
        self._a_save = act("Save .glitch", self.save_project, "Ctrl+S", "Save project (re-editable)")
        tb.addSeparator()
        self._a_undo = act("↶ Undo", self.undo, "Ctrl+Z")
        self._a_redo = act("↷ Redo", self.redo, "Ctrl+Y")
        tb.addSeparator()
        self._a_surprise = act("🎲 Surprise", self.surprise_me, "Ctrl+R", "Random glitch stack")
        # Looks menu (curated preset stacks)
        from .. import presets
        self._looks_btn = QToolButton()
        self._looks_btn.setText("✨ Looks")
        self._looks_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        looks_menu = QMenu(self._looks_btn)
        for name in presets.look_names():
            a = looks_menu.addAction(name)
            a.triggered.connect(lambda checked=False, n=name: self._apply_look(n))
        self._looks_btn.setMenu(looks_menu)
        tb.addWidget(self._looks_btn)
        tb.addSeparator()
        act("Fit", self.canvas.fit, "Ctrl+0", "Fit to window")
        act("100%", self.canvas.actual_size, "Ctrl+1", "Actual size")

    def _build_status(self) -> None:
        self._sb_info = QLabel("Open an image to begin")
        self._sb_render = QLabel("")
        self._sb_zoom = QLabel("")
        self.statusBar().addWidget(self._sb_info, 1)
        self.statusBar().addPermanentWidget(self._sb_render)
        self.statusBar().addPermanentWidget(self._sb_zoom)

    def _setup_timers(self) -> None:
        self._proxy_timer = QTimer(self)
        self._proxy_timer.setSingleShot(True)
        self._proxy_timer.setInterval(45)
        self._proxy_timer.timeout.connect(lambda: self._render(proxy=True))
        self._full_timer = QTimer(self)
        self._full_timer.setSingleShot(True)
        self._full_timer.setInterval(280)
        self._full_timer.timeout.connect(lambda: self._render(proxy=False))

    # ── document lifecycle ──────────────────────────────────────────────────
    def open_image(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Open Image", "", _OPEN_FILTER)
        if path:
            self.load_path(path)

    def load_path(self, path: str) -> None:
        if path.lower().endswith(".glitch"):
            self.load_project(path)
            return
        from ..engine.video import SourceVideo, is_video
        if is_video(path):
            try:
                vid = SourceVideo.from_file(path)
            except Exception as e:
                QMessageBox.critical(self, "Open failed", str(e))
                return
            if vid.read_rgb(0) is None:
                QMessageBox.warning(self, "Unsupported", "Could not read that video.")
                return
            self._install_document(Document.from_video(vid))
            return
        try:
            src = SourceImage.from_file(path)
        except Exception as e:
            QMessageBox.critical(self, "Open failed", str(e))
            return
        if src.clean_decoded() is None:
            QMessageBox.warning(self, "Unsupported", "Could not decode that image.")
            return
        self._install_document(Document.from_source(src))

    def _install_document(self, doc: Document) -> None:
        """Make `doc` the active document and refresh all panels + preview."""
        self._worker.clear_cache()
        self.doc = doc
        self.animation_panel.set_document(doc)
        base = doc.base_source
        clean = base.clean_decoded() if base else None
        self.canvas.set_original(ndarray_to_qimage(clean) if clean is not None else None)
        self.canvas._has_image = False  # force re-fit on first render
        self.layers.set_document(doc)
        idx = self.layers.current_doc_index()
        self.stack.set_layer(doc.layers[idx] if 0 <= idx < len(doc.layers) else None)
        self.params.set_operation(None)
        self._undo = [copy.deepcopy(doc.layers)]
        self._redo = []
        if doc.is_video():
            doc.frame = 0
        w, h = doc.canvas_size()
        kind = f"video · {doc.frame_count()}f" if doc.is_video() else f"{len(doc.layers)} layer(s)"
        self._sb_info.setText(f"{doc.name}  ·  {w}×{h}  ·  {kind}")
        self._update_actions_enabled()
        self._render(proxy=False)

    def load_project(self, path: str) -> None:
        from ..io.recipe import load_project as _load
        try:
            doc = _load(path)
        except Exception as e:
            QMessageBox.critical(self, "Open failed", str(e))
            return
        # Security: a .glitch can reference arbitrary external files via Inject
        # ops (their bytes get baked into the result). Warn and let the user drop
        # the references unless they trust the project.
        refs = [op.params.get("source", "") for layer in doc.layers for op in layer.ops
                if op.type_id == "byte.inject" and (op.params.get("source") or "").strip()]
        if refs:
            shown = "\n  ".join(refs[:6]) + ("\n  …" if len(refs) > 6 else "")
            keep = QMessageBox.question(
                self, "External file references",
                "This project reads these external files via Inject ops:\n  "
                f"{shown}\n\nOnly keep them if you trust this project. Keep the references?",
            ) == QMessageBox.StandardButton.Yes
            if not keep:
                for layer in doc.layers:
                    for op in layer.ops:
                        if op.type_id == "byte.inject":
                            op.params["source"] = ""
        self._install_document(doc)

    def save_project(self) -> None:
        if self.doc is None:
            return
        path, _ = QFileDialog.getSaveFileName(
            self, "Save Project", "glitch.glitch", "HexGlitcher project (*.glitch)")
        if not path:
            return
        from ..io.recipe import save_project
        try:
            save_project(self.doc, path)
            self._sb_render.setText(f"saved {os.path.basename(path)}")
        except Exception as e:
            QMessageBox.critical(self, "Save failed", str(e))

    def export_animation_action(self) -> None:
        if self.doc is None:
            return
        dlg = AnimationExportDialog(self.doc, self)
        if not dlg.exec():
            return
        opts = dlg.options()
        fmt = dlg.format()
        if fmt == "gif":
            path, _ = QFileDialog.getSaveFileName(
                self, "Export GIF", "glitch.gif", "GIF (*.gif)")
            if not path:
                return
            opts.pop("folder", None)
        elif fmt == "png":
            parent = QFileDialog.getExistingDirectory(
                self, "Choose parent folder for PNG sequence")
            if not parent:
                return
            path = os.path.join(parent, dlg.sequence_folder())
            opts.pop("folder", None)
            if os.path.isdir(path) and os.listdir(path):
                QMessageBox.warning(self, "Sequence folder exists",
                                    "Choose a new or empty sequence folder.")
                return
        else:
            path, _ = QFileDialog.getSaveFileName(
                self, "Export MP4", "glitched_animation.mp4", "MP4 (*.mp4)")
            if not path:
                return
        self._start_export(fmt, path, opts, f"Exporting {fmt.upper()}")

    def _start_export(self, kind: str, path: str, options: dict, label: str) -> None:
        if self.doc is None or self._export_thread is not None:
            return
        thread = QThread(self)
        worker = AnimationExportWorker(self.doc.snapshot(), kind, path, options)
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.progress.connect(self._on_export_progress)
        worker.succeeded.connect(self._on_export_succeeded)
        worker.failed.connect(self._on_export_failed)
        worker.cancelled.connect(self._on_export_cancelled)
        worker.done.connect(thread.quit, Qt.ConnectionType.DirectConnection)
        thread.finished.connect(worker.deleteLater)
        thread.finished.connect(thread.deleteLater)
        thread.finished.connect(self._finish_export)
        self._export_thread = thread
        self._export_worker = worker
        self._export_progress = QProgressDialog(label, "Cancel", 0, 1000, self)
        self._export_progress.setWindowModality(Qt.WindowModality.WindowModal)
        self._export_progress.setMinimumDuration(0)
        self._export_progress.setAutoClose(False)
        self._export_progress.setAutoReset(False)
        self._export_progress.setValue(0)
        self._export_progress.canceled.connect(worker.cancel_event.set)
        thread.start()
        self._export_progress.show()

    def _on_export_progress(self, done: int, total: int, phase: str) -> None:
        if self._export_progress is None:
            return
        total = max(1, int(total))
        self._export_progress.setLabelText(f"{phase}: {done:,} / {total:,}")
        self._export_progress.setValue(min(1000, int(done * 1000 // total)))

    def _on_export_succeeded(self, path: str, count: int) -> None:
        self._sb_render.setText(f"exported {count:,} frames · {os.path.basename(path)}")

    def _on_export_failed(self, message: str) -> None:
        QMessageBox.critical(self, "Export failed", message)

    def _on_export_cancelled(self) -> None:
        self._sb_render.setText("Animation export cancelled")

    def _finish_export(self) -> None:
        if self._export_progress is not None:
            self._export_progress.close()
        self._export_thread = None
        self._export_worker = None
        self._export_progress = None

    # ── render controller ────────────────────────────────────────────────────
    def _schedule(self) -> None:
        if self.doc is None:
            return
        self._proxy_timer.start()
        self._full_timer.start()

    def _on_committed(self) -> None:
        self._push_history()
        self._schedule()

    def _proxy_dim(self) -> int:
        vp = self.canvas.viewport().size()
        return max(256, min(1600, max(vp.width(), vp.height())))

    def _render(self, proxy: bool) -> None:
        if self.doc is None:
            return
        self.animation_panel.set_document(self.doc)
        if self._a_animation.isChecked():
            return
        if proxy:
            self._full_timer.start()  # ensure a full pass still follows
        dim = self._proxy_dim() if proxy else None
        self._sb_render.setText("● rendering…")
        self._worker.submit(self.doc.snapshot(), dim)

    def _on_preview(self, qimg: QImage, rid: int, ok: bool) -> None:
        if rid < self._last_shown:
            return
        self._last_shown = rid
        if self._a_animation.isChecked():
            return
        self.canvas.set_image(qimg, self.doc.canvas_size() if self.doc else None)
        self._sb_render.setText("" if ok else "⚠ decode fell back to original")
        self._sb_zoom.setText(f"{self.canvas.zoom_percent()}%")

    def _on_animation_frame(self, qimg: QImage, decoded_ok: bool) -> None:
        if not self._a_animation.isChecked() or self.doc is None:
            return
        self.canvas.set_image(qimg, self.doc.canvas_size())
        self._sb_render.setText("Animation preview" if decoded_ok
                                else "⚠ animation frame used decode fallback")
        self._sb_zoom.setText(f"{self.canvas.zoom_percent()}%")

    def _on_evolution_rules_changed(self, rules) -> None:
        if self.doc is None:
            return
        self.doc.evolution_rules = list(rules)
        self.animation_panel.set_document(self.doc)

    def _set_animation_preview(self, active: bool) -> None:
        if active and self.doc is None:
            self._a_animation.blockSignals(True)
            self._a_animation.setChecked(False)
            self._a_animation.blockSignals(False)
            return
        self.animation_panel.setVisible(active)
        self.animation_panel.set_active(active)
        if active:
            self.animation_panel.set_document(self.doc)
        else:
            self._render(proxy=False)

    def _on_failed(self, rid: int) -> None:
        self._sb_render.setText("⚠ render failed")

    # ── undo / redo ───────────────────────────────────────────────────────────
    def _push_history(self) -> None:
        if self.doc is None:
            return
        self._undo.append(copy.deepcopy(self.doc.layers))
        self._redo.clear()
        if len(self._undo) > 100:
            self._undo.pop(0)
        self._update_actions_enabled()

    def undo(self) -> None:
        if self.doc is None or len(self._undo) < 2:
            return
        self._redo.append(self._undo.pop())
        self.doc.layers = copy.deepcopy(self._undo[-1])
        self._refresh_after_state_change()

    def redo(self) -> None:
        if self.doc is None or not self._redo:
            return
        state = self._redo.pop()
        self._undo.append(state)
        self.doc.layers = copy.deepcopy(state)
        self._refresh_after_state_change()

    def _refresh_after_state_change(self) -> None:
        self.layers.set_document(self.doc)
        idx = self.layers.current_doc_index()
        self.stack.set_layer(self.doc.layers[idx] if 0 <= idx < len(self.doc.layers) else None)
        self.params.set_operation(None)
        self._update_actions_enabled()
        self._render(proxy=False)

    # ── panel callbacks ────────────────────────────────────────────────────────
    def _on_layer_selected(self, idx: int) -> None:
        if self.doc and 0 <= idx < len(self.doc.layers):
            self.stack.set_layer(self.doc.layers[idx])
        else:
            self.stack.set_layer(None)
        self.params.set_operation(self.stack.selected_op())

    # ── surprise / export ──────────────────────────────────────────────────────
    def surprise_me(self) -> None:
        if self.doc is None:
            return
        from .. import presets
        presets.apply_surprise(self.doc)
        self._refresh_after_state_change()
        self._push_history()

    def _apply_look(self, name: str) -> None:
        if self.doc is None:
            return
        from .. import presets
        presets.apply_look(self.doc, name)
        self._refresh_after_state_change()
        self._push_history()

    def export_image(self) -> None:
        if self.doc is None:
            return
        path, _ = QFileDialog.getSaveFileName(
            self, "Export Image", "glitched.png",
            "PNG (*.png);;JPEG (*.jpg);;WebP (*.webp);;TIFF (*.tif)")
        if not path:
            return
        from ..io.export import export_document
        try:
            export_document(self.doc, path)
            self._sb_render.setText(f"exported {os.path.basename(path)}")
        except Exception as e:
            QMessageBox.critical(self, "Export failed", str(e))

    def _update_actions_enabled(self) -> None:
        has = self.doc is not None
        for a in (self._a_export, self._a_surprise, self._a_save, self._a_gif,
                  self._a_animation, self._looks_btn):
            a.setEnabled(has)
        self._a_undo.setEnabled(has and len(self._undo) >= 2)
        self._a_redo.setEnabled(has and bool(self._redo))

    # ── compare (hold backslash) ────────────────────────────────────────────────
    def keyPressEvent(self, e) -> None:  # noqa: N802
        if e.key() == Qt.Key.Key_Backslash and not e.isAutoRepeat():
            self.canvas.set_compare(True)
        else:
            super().keyPressEvent(e)

    def keyReleaseEvent(self, e) -> None:  # noqa: N802
        if e.key() == Qt.Key.Key_Backslash and not e.isAutoRepeat():
            self.canvas.set_compare(False)
        else:
            super().keyReleaseEvent(e)

    # ── drag & drop ──────────────────────────────────────────────────────────────
    def dragEnterEvent(self, e) -> None:  # noqa: N802
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e) -> None:  # noqa: N802
        for url in e.mimeData().urls():
            p = url.toLocalFile()
            if p:
                self.load_path(p)
                break

    # ── shutdown ───────────────────────────────────────────────────────────────
    def closeEvent(self, e) -> None:  # noqa: N802
        if self._export_worker is not None:
            self._export_worker.cancel_event.set()
        if self._export_thread is not None:
            self._export_thread.wait()
        self.animation_panel.shutdown()
        self._animation_render_thread.quit()
        self._animation_render_thread.wait()
        self._animation_thread.quit()
        self._animation_thread.wait()
        self.animation_panel.cleanup_cache()
        self._thread.quit()
        self._thread.wait(2000)
        super().closeEvent(e)
