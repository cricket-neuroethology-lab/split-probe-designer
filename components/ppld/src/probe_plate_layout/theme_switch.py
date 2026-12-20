"""Standalone fallback for the shared D1 Light/Dark segmented switch."""
from __future__ import annotations

from PyQt6 import QtCore, QtGui, QtWidgets


class _ThemeCircleButton(QtWidgets.QToolButton):
    """A native button with a theme-invariant circle drawn in logical pixels."""

    _COLORS = {
        "light": ("#FFFFFF", "#000000"),
        "dark": ("#000000", "#FFFFFF"),
    }

    def __init__(self, mode: str, parent: QtWidgets.QWidget | None = None) -> None:
        super().__init__(parent)
        self._mode = "dark" if str(mode).strip().lower() == "dark" else "light"

    def circle_colors(self) -> tuple[str, str]:
        return self._COLORS[self._mode]

    def paintEvent(self, event: QtGui.QPaintEvent) -> None:  # noqa: N802 - Qt API
        super().paintEvent(event)
        fill, stroke = self.circle_colors()
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing, True)
        circle = QtCore.QRectF(self.width() / 2 - 7, self.height() / 2 - 7, 14, 14)
        pen = QtGui.QPen(QtGui.QColor(stroke), 1.5)
        pen.setCosmetic(True)
        painter.setPen(pen)
        painter.setBrush(QtGui.QColor(fill))
        painter.drawEllipse(circle)


class ThemeSegmentedSwitch(QtWidgets.QWidget):
    """Two icon-only, keyboard-accessible, mutually exclusive theme segments."""

    themeSelected = QtCore.pyqtSignal(str)

    def __init__(self, active_theme: str = "light", parent: QtWidgets.QWidget | None = None) -> None:
        super().__init__(parent)
        self.setProperty("d1ThemeSwitch", True)
        self.setFixedSize(64, 30)
        layout = QtWidgets.QHBoxLayout(self)
        layout.setContentsMargins(2, 1, 2, 1)
        layout.setSpacing(0)

        self._group = QtWidgets.QButtonGroup(self)
        self._group.setExclusive(True)
        self._buttons: dict[str, QtWidgets.QToolButton] = {}
        for mode, tooltip in (("light", "Light mode"), ("dark", "Dark mode")):
            button = _ThemeCircleButton(mode, self)
            button.setProperty("d1ThemeSegment", True)
            button.setProperty("themeMode", mode)
            button.setCheckable(True)
            button.setAutoExclusive(True)
            button.setAutoRaise(False)
            button.setText("")
            button.setFixedSize(30, 28)
            button.setToolTip(tooltip)
            button.setAccessibleName(tooltip)
            button.setFocusPolicy(QtCore.Qt.FocusPolicy.StrongFocus)
            button.clicked.connect(lambda checked=False, selected=mode: self._emit_selection(selected, checked))
            self._group.addButton(button)
            self._buttons[mode] = button
            layout.addWidget(button)
        self.set_theme(active_theme)

    def _emit_selection(self, mode: str, checked: bool) -> None:
        if checked:
            self.themeSelected.emit(mode)

    def button(self, mode: str) -> QtWidgets.QToolButton:
        return self._buttons[str(mode).strip().lower()]

    def theme(self) -> str:
        return "dark" if self._buttons["dark"].isChecked() else "light"

    def set_theme(self, mode: str) -> None:
        normalized = "dark" if str(mode).strip().lower() == "dark" else "light"
        button = self._buttons[normalized]
        button.blockSignals(True)
        button.setChecked(True)
        button.blockSignals(False)

