"""Compact editor for per-operation, per-parameter Evolution rules."""
from __future__ import annotations

import math
import sys
from dataclasses import replace

from PySide6.QtCore import QRect, Qt, QSettings, Signal, QLocale
from PySide6.QtGui import QDoubleValidator, QGuiApplication
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDoubleSpinBox, QHBoxLayout, QLayout, QLabel,
    QLineEdit, QMessageBox, QPushButton, QTableWidget, QTableWidgetItem,
    QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
)

from ..engine.animation_rules import AnimationBehavior, AnimationCurve, AnimationRule
from ..engine.document import Document
from ..ops import register_builtin_ops

_GEOMETRY_KEY = "Animation/EvolutionEditor/geometry"


def _geometry_settings() -> QSettings:
    return QSettings(QSettings.Format.IniFormat, QSettings.Scope.UserScope,
                      "HexGlitcher", "HexGlitcher")


class EvolutionEditor(QDialog):
    rulesChanged = Signal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Evolution Editor")
        self._settings = _geometry_settings()
        self._restore_initial_geometry()
        self.finished.connect(self._save_geometry)
        self._document: Document | None = None
        self._rules: list[AnimationRule] = []
        root = QVBoxLayout(self)
        root.addWidget(QLabel(
            "Animate numeric parameters independently. Pixel Sort threshold values are "
            "swapped at render time if their independent trajectories cross."))
        body = QHBoxLayout()
        left = QVBoxLayout()
        self._tree = QTreeWidget()
        self._tree.setHeaderLabels(["Effect instances · animatable parameters"])
        self._add = QPushButton("Add selected parameter")
        self._add.clicked.connect(self._add_selected)
        left.addWidget(self._tree, 1)
        left.addWidget(self._add)
        body.addLayout(left, 1)
        self._table = QTableWidget(0, 9)
        self._table.setHorizontalHeaderLabels(
            ["Effect · parameter", "Enabled", "Minimum", "Maximum", "Speed",
             "Behavior", "Curve", "Phase", ""])
        self._table.verticalHeader().setVisible(False)
        self._table.setAlternatingRowColors(True)
        self._table.setMinimumWidth(720)
        self._table.horizontalHeader().setStretchLastSection(False)
        body.addWidget(self._table, 2)
        root.addLayout(body, 1)
        close = QPushButton("Close")
        close.clicked.connect(self.accept)
        buttons = QHBoxLayout()
        buttons.addStretch(1)
        buttons.addWidget(close)
        root.addLayout(buttons)
        self._tree.itemSelectionChanged.connect(self._sync_add_enabled)
        # Allow the dialog to fit a smaller display instead of letting the
        # aggregate child size hints push restored geometry off-screen.
        root.setSizeConstraint(QLayout.SizeConstraint.SetNoConstraint)

    def _restore_initial_geometry(self) -> None:
        saved = self._settings.value(_GEOMETRY_KEY)
        restored = bool(saved) and self.restoreGeometry(saved)
        if not restored:
            app = QGuiApplication.instance()
            screen = app.primaryScreen() if app is not None else None
            available = screen.availableGeometry() if screen is not None else QRect(0, 0, 1400, 600)
            self.resize(min(1460, available.width()), min(600, available.height()))
            if self.parentWidget() is not None:
                center = self.parentWidget().window().frameGeometry().center()
            else:
                center = available.center()
            frame = self.frameGeometry()
            self.move(center.x() - frame.width() // 2, center.y() - frame.height() // 2)
        self._fit_to_available_screen()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        # Native frame margins are only reliable once the window is shown.
        self._fit_to_available_screen()

    def _fit_to_available_screen(self) -> None:
        app = QGuiApplication.instance()
        if app is None or not app.screens():
            return
        frame = self.frameGeometry()
        screen = app.screenAt(frame.center())
        if screen is None:
            screen = max(app.screens(), key=lambda candidate:
                         candidate.availableGeometry().intersected(frame).width()
                         * candidate.availableGeometry().intersected(frame).height())
            if not frame.intersects(screen.availableGeometry()):
                screen = app.primaryScreen() or screen
        available = screen.availableGeometry()
        client = self.geometry()
        left_margin = max(0, client.left() - frame.left())
        top_margin = max(0, client.top() - frame.top())
        right_margin = max(0, frame.right() - client.right())
        bottom_margin = max(0, frame.bottom() - client.bottom())
        width = min(max(1, frame.width()), available.width())
        height = min(max(1, frame.height()), available.height())
        x = min(max(frame.left(), available.left()), available.right() - width + 1)
        y = min(max(frame.top(), available.top()), available.bottom() - height + 1)
        self.setGeometry(x + left_margin, y + top_margin,
                         max(1, width - left_margin - right_margin),
                         max(1, height - top_margin - bottom_margin))

    def _save_geometry(self, *_args) -> None:
        self._settings.setValue(_GEOMETRY_KEY, self.saveGeometry())
        self._settings.sync()

    @staticmethod
    def _parameter_specs(document: Document):
        register_builtin_ops()
        for layer_index, layer in enumerate(document.layers):
            for operation_index, op in enumerate(layer.ops):
                specs = [spec for spec in op.optype.params
                         if spec.animatable and spec.kind in ("int", "float")
                         and spec.min is not None and spec.max is not None]
                if specs:
                    label = (f"{op.display_name()} · {op.type_id} · "
                             f"L{layer_index + 1} / #{operation_index + 1} · {op.uid[:8]}")
                    yield op, label, specs

    def set_document(self, document: Document | None) -> None:
        self._document = document.snapshot() if document is not None else None
        self._rules = list(self._document.evolution_rules) if self._document else []
        self._tree.clear()
        if self._document is not None:
            for op, label, specs in self._parameter_specs(self._document):
                parent = QTreeWidgetItem([label])
                parent.setData(0, Qt.ItemDataRole.UserRole, None)
                self._tree.addTopLevelItem(parent)
                for spec in specs:
                    child = QTreeWidgetItem([f"{spec.label} ({spec.key})"])
                    child.setToolTip(0, spec.help or f"Animatable {spec.kind} parameter")
                    child.setData(0, Qt.ItemDataRole.UserRole + 1, child.text(0))
                    child.setData(0, Qt.ItemDataRole.UserRole,
                                  (op.uid, spec.key, spec.min, spec.max,
                                   spec.kind, spec.default, spec.animation_span))
                    parent.addChild(child)
                parent.setExpanded(True)
        self._rebuild_table()
        self._sync_tree_markers()
        self._sync_add_enabled()

    def _sync_add_enabled(self) -> None:
        selected = self._tree.selectedItems()
        data = selected[0].data(0, Qt.ItemDataRole.UserRole) if selected else None
        self._add.setEnabled(bool(data and not any(
            rule.operation_uid == data[0] and rule.parameter == data[1]
            for rule in self._rules)))

    def _sync_tree_markers(self) -> None:
        existing = {(rule.operation_uid, rule.parameter) for rule in self._rules}
        for top_index in range(self._tree.topLevelItemCount()):
            parent = self._tree.topLevelItem(top_index)
            for child_index in range(parent.childCount()):
                child = parent.child(child_index)
                data = child.data(0, Qt.ItemDataRole.UserRole)
                base = child.data(0, Qt.ItemDataRole.UserRole + 1)
                child.setText(0, f"✓ {base}" if (data[0], data[1]) in existing else base)

    def _add_selected(self) -> None:
        selected = self._tree.selectedItems()
        data = selected[0].data(0, Qt.ItemDataRole.UserRole) if selected else None
        if not data:
            return
        op_uid, parameter, valid_min, valid_max, kind, current, configured_span = data
        lo, hi = float(valid_min), float(valid_max)
        span = float(configured_span) if configured_span is not None else (hi - lo) * 0.1
        center = float(current)
        minimum, maximum = max(lo, center - span), min(hi, center + span)
        if kind == "int":
            minimum, maximum = int(round(minimum)), int(round(maximum))
        if minimum == maximum:
            minimum, maximum = lo, hi
        self._rules.append(AnimationRule(op_uid, parameter, minimum, maximum))
        self._changed()

    @staticmethod
    def _line(value: float, *, nonnegative=False) -> QLineEdit:
        edit = QLineEdit(format(value, ".15g"))
        validator = QDoubleValidator(0.0 if nonnegative else -sys.float_info.max,
                                     sys.float_info.max, 15, edit)
        validator.setNotation(QDoubleValidator.Notation.ScientificNotation)
        validator.setLocale(QLocale.c())
        edit.setValidator(validator)
        edit.setToolTip("Enter a finite numeric value; scientific notation is accepted.")
        return edit

    @staticmethod
    def _bound(value: float, minimum: float, maximum: float, kind: str) -> QDoubleSpinBox:
        spin = QDoubleSpinBox()
        spin.setRange(minimum, maximum)
        spin.setDecimals(0 if kind == "int" else 6)
        spin.setSingleStep(1.0 if kind == "int" else 0.01)
        spin.setValue(value)
        spin.setKeyboardTracking(False)
        return spin

    def _rebuild_table(self) -> None:
        self._table.setRowCount(0)
        operations = {}
        if self._document is not None:
            operations = {op.uid: op for layer in self._document.layers for op in layer.ops}
        for index, rule in enumerate(self._rules):
            row = self._table.rowCount()
            self._table.insertRow(row)
            op = operations.get(rule.operation_uid)
            spec = op.optype.spec(rule.parameter) if op is not None else None
            label = (f"{op.display_name()} · {rule.parameter}" if op is not None
                     else f"Missing effect · {rule.operation_uid[:8]} · {rule.parameter}")
            name = QTableWidgetItem(label)
            name.setToolTip(f"Operation UID: {rule.operation_uid}\nRule UID: {rule.uid}")
            self._table.setItem(row, 0, name)
            enabled = QCheckBox()
            enabled.setChecked(rule.enabled)
            enabled.stateChanged.connect(lambda value, i=index:
                                         self._replace(i, enabled=bool(value)))
            self._table.setCellWidget(row, 1, self._center(enabled))
            if spec is not None and spec.min is not None and spec.max is not None:
                lo, hi = float(spec.min), float(spec.max)
                kind = spec.kind
            else:
                lo, hi, kind = min(rule.minimum, rule.maximum), max(rule.minimum, rule.maximum), "float"
                if lo == hi:
                    lo, hi = lo - 1.0, hi + 1.0
            for column, value in ((2, rule.minimum), (3, rule.maximum)):
                spin = self._bound(value, lo, hi, kind)
                spin.valueChanged.connect(lambda v, i=index, c=column:
                                          self._bound_changed(i, c, v))
                self._table.setCellWidget(row, column, spin)
            speed = self._line(rule.speed, nonnegative=True)
            speed.editingFinished.connect(lambda i=index, w=speed: self._line_changed(i, "speed", w))
            self._table.setCellWidget(row, 4, speed)
            behavior = QComboBox()
            for value in AnimationBehavior:
                behavior.addItem(value.value.replace("-", " ").title(), value)
            behavior.setCurrentIndex(behavior.findData(rule.behavior))
            behavior.currentIndexChanged.connect(lambda _v, i=index, w=behavior:
                                                 self._replace(i, behavior=w.currentData()))
            self._table.setCellWidget(row, 5, behavior)
            curve = QComboBox()
            for value in AnimationCurve:
                curve.addItem(value.value.title(), value)
            curve.setCurrentIndex(curve.findData(rule.curve))
            curve.currentIndexChanged.connect(lambda _v, i=index, w=curve:
                                              self._replace(i, curve=w.currentData()))
            self._table.setCellWidget(row, 6, curve)
            phase = self._line(rule.phase)
            phase.editingFinished.connect(lambda i=index, w=phase: self._line_changed(i, "phase", w))
            self._table.setCellWidget(row, 7, phase)
            remove = QPushButton("Remove")
            remove.clicked.connect(lambda _checked=False, i=index: self._remove(i))
            self._table.setCellWidget(row, 8, remove)
        self._table.resizeColumnsToContents()

    @staticmethod
    def _center(widget: QWidget) -> QWidget:
        host = QWidget()
        layout = QHBoxLayout(host)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(widget)
        return host

    def _bound_changed(self, index: int, column: int, value: float) -> None:
        rule = self._rules[index]
        changes = {"minimum" if column == 2 else "maximum": value}
        if column == 2 and value > rule.maximum:
            changes["maximum"] = value
        elif column == 3 and value < rule.minimum:
            changes["minimum"] = value
        self._replace(index, **changes)

    def _line_changed(self, index: int, key: str, edit: QLineEdit) -> None:
        try:
            value = float(edit.text())
            if not math.isfinite(value) or (key == "speed" and value < 0):
                raise ValueError
            self._replace(index, **{key: value})
        except (ValueError, OverflowError):
            self._rebuild_table()
            QMessageBox.warning(self, "Invalid value", "Enter a finite value; speed must be non-negative.")

    def _replace(self, index: int, **changes) -> None:
        try:
            self._rules[index] = replace(self._rules[index], **changes)
        except ValueError as exc:
            QMessageBox.warning(self, "Invalid animation rule", str(exc))
            self._rebuild_table()
            return
        self._changed()

    def _remove(self, index: int) -> None:
        del self._rules[index]
        self._changed()

    def _changed(self) -> None:
        self._rebuild_table()
        self._sync_tree_markers()
        self._sync_add_enabled()
        self.rulesChanged.emit(tuple(self._rules))

    @property
    def rules(self) -> tuple[AnimationRule, ...]:
        return tuple(self._rules)
