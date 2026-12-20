"""Line-edit based integer field for animation ranges larger than Qt spin boxes."""
from __future__ import annotations

import sys

from PySide6.QtCore import QRegularExpression, Signal
from PySide6.QtGui import QRegularExpressionValidator
from PySide6.QtWidgets import QLineEdit

class LargeIntegerField(QLineEdit):
    valueChanged = Signal(object)

    def __init__(self, value: int, minimum: int, maximum: int | None = None,
                 parent=None) -> None:
        super().__init__(parent)
        self._minimum = int(minimum)
        self._maximum = int(maximum) if maximum is not None else None
        self._value = self._clamp(int(value))
        max_digits = sys.get_int_max_str_digits() or 4300
        self.setValidator(QRegularExpressionValidator(
            QRegularExpression(fr"[0-9]{{0,{max_digits}}}"), self))
        self.setText(str(self._value))
        self.setMaximumWidth(150)
        self.editingFinished.connect(self.commit)

    def _clamp(self, value: int) -> int:
        value = max(self._minimum, int(value))
        return min(self._maximum, value) if self._maximum is not None else value

    def value(self) -> int:
        return self._value

    def set_value(self, value: int, emit: bool = True) -> None:
        value = self._clamp(value)
        changed = value != self._value
        self._value = value
        self.setText(str(value))
        if changed and emit:
            self.valueChanged.emit(value)

    def commit(self) -> None:
        try:
            value = self._clamp(int(self.text().strip()))
        except ValueError:
            value = self._value
        self.set_value(value)
