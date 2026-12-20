"""Standalone fallback for the shared D1 Light/Dark capsule toggle."""
from __future__ import annotations

from PyQt6 import QtCore, QtGui, QtWidgets


class ThemeToggleSwitch(QtWidgets.QAbstractButton):
    """Single, icon-free, keyboard-accessible Light/Dark toggle."""

    themeSelected = QtCore.pyqtSignal(str)

    TRACK_WIDTH = 44
    TRACK_HEIGHT = 24
    KNOB_DIAMETER = 18
    INNER_PADDING = 3
    RIGHT_MARGIN = 12

    def __init__(self, active_theme: str = "light", parent: QtWidgets.QWidget | None = None) -> None:
        super().__init__(parent)
        self._hovered = False
        self.setCheckable(True)
        self.setAccessibleName("Color theme")
        self.setFocusPolicy(QtCore.Qt.FocusPolicy.StrongFocus)
        self.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        self.setFixedSize(self.TRACK_WIDTH, self.TRACK_HEIGHT)
        self.clicked.connect(self._emit_selection)
        self.set_theme(active_theme)

    def theme(self) -> str:
        return "dark" if self.isChecked() else "light"

    def set_theme(self, mode: str) -> None:
        normalized = "dark" if str(mode).strip().lower() == "dark" else "light"
        self.blockSignals(True)
        self.setChecked(normalized == "dark")
        self.blockSignals(False)
        self._update_tooltip()
        self.update()

    def _emit_selection(self, checked: bool) -> None:
        self._update_tooltip()
        self.themeSelected.emit("dark" if checked else "light")

    def _update_tooltip(self) -> None:
        self.setToolTip("Switch to light mode" if self.isChecked() else "Switch to dark mode")

    def keyPressEvent(self, event: QtGui.QKeyEvent) -> None:  # noqa: N802 - Qt API
        if event.key() in (QtCore.Qt.Key.Key_Return, QtCore.Qt.Key.Key_Enter):
            self.click()
            event.accept()
            return
        super().keyPressEvent(event)

    def enterEvent(self, event: QtCore.QEvent) -> None:  # noqa: N802 - Qt API
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event: QtCore.QEvent) -> None:  # noqa: N802 - Qt API
        self._hovered = False
        self.update()
        super().leaveEvent(event)

    def focusInEvent(self, event: QtGui.QFocusEvent) -> None:  # noqa: N802 - Qt API
        self.update()
        super().focusInEvent(event)

    def focusOutEvent(self, event: QtGui.QFocusEvent) -> None:  # noqa: N802 - Qt API
        self.update()
        super().focusOutEvent(event)

    def paintEvent(self, event: QtGui.QPaintEvent) -> None:  # noqa: N802 - Qt API
        del event
        dark = self.isChecked()
        if dark:
            track_fill = "#57616B" if self._hovered else "#4A535D"
            track_border = "#7A858F" if self._hovered else "#6C7782"
            knob_fill, knob_border = "#000000", "#FFFFFF"
        else:
            track_fill = "#C8CFD6" if self._hovered else "#D5DADF"
            track_border = "#89949E" if self._hovered else "#9AA4AE"
            knob_fill, knob_border = "#FFFFFF", "#000000"

        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing, True)
        top = (self.height() - self.TRACK_HEIGHT) / 2
        track = QtCore.QRectF(0.5, top + 0.5, self.TRACK_WIDTH - 1, self.TRACK_HEIGHT - 1)
        track_pen = QtGui.QPen(QtGui.QColor(track_border), 1.0)
        track_pen.setCosmetic(True)
        painter.setPen(track_pen)
        painter.setBrush(QtGui.QColor(track_fill))
        painter.drawRoundedRect(track, 11.5, 11.5)

        knob_left = self.TRACK_WIDTH - self.INNER_PADDING - self.KNOB_DIAMETER if dark else self.INNER_PADDING
        knob_top = (self.height() - self.KNOB_DIAMETER) / 2
        knob = QtCore.QRectF(knob_left, knob_top, self.KNOB_DIAMETER, self.KNOB_DIAMETER)
        knob_pen = QtGui.QPen(QtGui.QColor(knob_border), 1.0)
        knob_pen.setCosmetic(True)
        painter.setPen(knob_pen)
        painter.setBrush(QtGui.QColor(knob_fill))
        painter.drawEllipse(knob)

        if self.hasFocus():
            focus = QtGui.QColor(self.palette().color(QtGui.QPalette.ColorRole.Highlight))
            focus.setAlpha(180)
            focus_pen = QtGui.QPen(focus, 1.25)
            focus_pen.setCosmetic(True)
            painter.setPen(focus_pen)
            painter.setBrush(QtCore.Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(track.adjusted(-1, -1, 1, 1), 12.5, 12.5)
