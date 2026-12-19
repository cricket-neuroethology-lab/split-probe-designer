"""D1 application-surface design tokens for the SPD Qt shell.

The module owns presentation only.  Scientific and exported-artifact palettes
are deliberately outside this contract.
"""
from __future__ import annotations

from dataclasses import dataclass

from PyQt6 import QtGui, QtWidgets


@dataclass(frozen=True)
class D1Metrics:
    spacing_xs: int = 4
    spacing_s: int = 8
    spacing_m: int = 12
    spacing_l: int = 16
    control_height: int = 28
    control_radius: int = 6
    surface_radius: int = 9


METRICS = D1Metrics()

LIGHT_TOKENS = {
    "window": "#F4F6F8",
    "surface": "#FFFFFF",
    "surface_alt": "#EEF2F6",
    "surface_elevated": "#FFFFFF",
    "text": "#18212B",
    "text_secondary": "#52606D",
    "text_disabled": "#8A96A3",
    "border": "#CBD3DC",
    "border_strong": "#718096",
    "accent": "#1769AA",
    "accent_text": "#FFFFFF",
    "selection": "#D7E9F8",
    "selection_text": "#102A43",
    "focus": "#2684C7",
    "success": "#236B3A",
    "warning": "#8A5600",
    "error": "#A12622",
    "link": "#0F5F9E",
}


def apply_design_system(app: QtWidgets.QApplication) -> None:
    """Apply the bounded D1 light presentation to an existing application."""
    app.setStyle("Fusion")
    app.setProperty("spdD1Design", True)
    app.setProperty("spdD1BaseStyle", "Fusion")
    app.setProperty("spdInterfaceTheme", "light")
    app.setPalette(_palette(LIGHT_TOKENS))
    app.setStyleSheet(_stylesheet(LIGHT_TOKENS))


def mark_card(widget: QtWidgets.QWidget, *, elevated: bool = False) -> None:
    """Mark an existing container as a D1 card without changing its layout."""
    widget.setProperty("d1Card", True)
    widget.setProperty("d1Elevated", elevated)


def _palette(tokens: dict[str, str]) -> QtGui.QPalette:
    palette = QtGui.QPalette()
    roles = {
        QtGui.QPalette.ColorRole.Window: "window",
        QtGui.QPalette.ColorRole.WindowText: "text",
        QtGui.QPalette.ColorRole.Base: "surface",
        QtGui.QPalette.ColorRole.AlternateBase: "surface_alt",
        QtGui.QPalette.ColorRole.ToolTipBase: "surface_elevated",
        QtGui.QPalette.ColorRole.ToolTipText: "text",
        QtGui.QPalette.ColorRole.Text: "text",
        QtGui.QPalette.ColorRole.Button: "surface",
        QtGui.QPalette.ColorRole.ButtonText: "text",
        QtGui.QPalette.ColorRole.Highlight: "selection",
        QtGui.QPalette.ColorRole.HighlightedText: "selection_text",
        QtGui.QPalette.ColorRole.Link: "link",
        QtGui.QPalette.ColorRole.PlaceholderText: "text_secondary",
    }
    for role, token in roles.items():
        palette.setColor(role, QtGui.QColor(tokens[token]))
    for role in (
        QtGui.QPalette.ColorRole.WindowText,
        QtGui.QPalette.ColorRole.Text,
        QtGui.QPalette.ColorRole.ButtonText,
    ):
        palette.setColor(
            QtGui.QPalette.ColorGroup.Disabled,
            role,
            QtGui.QColor(tokens["text_disabled"]),
        )
    return palette


def _stylesheet(c: dict[str, str]) -> str:
    return f"""
        QMainWindow, QDialog {{ background: {c['window']}; color: {c['text']}; }}
        QWidget[d1Card="true"] {{
            background: {c['surface']}; border: 1px solid {c['border']};
            border-radius: {METRICS.surface_radius}px;
        }}
        QLabel[d1Heading="true"] {{ font-size: 15px; font-weight: 600; color: {c['text']}; }}
        QPushButton, QToolButton {{
            min-height: {METRICS.control_height}px; padding: 0 {METRICS.spacing_m}px;
            background: {c['surface']}; color: {c['text']};
            border: 1px solid {c['border']}; border-radius: {METRICS.control_radius}px;
        }}
        QPushButton:hover, QToolButton:hover {{ border-color: {c['border_strong']}; background: {c['surface_alt']}; }}
        QPushButton:pressed, QToolButton:pressed {{ border-color: {c['accent']}; }}
        QPushButton:disabled, QToolButton:disabled {{ color: {c['text_disabled']}; background: {c['surface_alt']}; }}
        QPushButton[actionRole="primary"] {{ background: {c['accent']}; color: {c['accent_text']}; border-color: {c['accent']}; font-weight: 600; }}
        QPushButton[actionRole="destructive"] {{ color: {c['error']}; }}
        QLineEdit, QPlainTextEdit, QTextEdit, QComboBox, QAbstractSpinBox {{
            min-height: {METRICS.control_height}px; background: {c['surface']}; color: {c['text']};
            border: 1px solid {c['border']}; border-radius: {METRICS.control_radius}px;
        }}
        QLineEdit, QComboBox, QAbstractSpinBox {{ padding: 0 {METRICS.spacing_s}px; }}
        QLineEdit:focus, QPlainTextEdit:focus, QTextEdit:focus, QComboBox:focus,
        QAbstractSpinBox:focus, QPushButton:focus, QToolButton:focus {{ border: 2px solid {c['focus']}; }}
        QGroupBox {{
            background: {c['surface']}; border: 1px solid {c['border']};
            border-radius: {METRICS.surface_radius}px; margin-top: {METRICS.spacing_m}px;
            padding-top: {METRICS.spacing_s}px;
        }}
        QGroupBox::title {{ subcontrol-origin: margin; left: {METRICS.spacing_m}px; padding: 0 {METRICS.spacing_xs}px; font-weight: 600; }}
        QTabWidget::pane {{ border: 1px solid {c['border']}; background: {c['surface']}; }}
        QTabBar::tab {{ padding: {METRICS.spacing_s}px {METRICS.spacing_l}px; color: {c['text_secondary']}; }}
        QTabBar::tab:selected {{ color: {c['accent']}; border-bottom: 2px solid {c['accent']}; font-weight: 600; }}
        QHeaderView::section {{ background: {c['surface_alt']}; color: {c['text_secondary']}; padding: {METRICS.spacing_s}px; border: 0; border-bottom: 1px solid {c['border']}; }}
        QTableView {{ gridline-color: {c['border']}; selection-background-color: {c['selection']}; selection-color: {c['selection_text']}; }}
        QProgressBar {{ border: 1px solid {c['border']}; border-radius: {METRICS.control_radius}px; text-align: center; }}
        QProgressBar::chunk {{ background: {c['accent']}; border-radius: {METRICS.control_radius - 1}px; }}
        QToolTip, QMenu {{ background: {c['surface_elevated']}; color: {c['text']}; border: 1px solid {c['border_strong']}; }}
        QMenu::item:selected {{ background: {c['selection']}; color: {c['selection_text']}; }}
        QStatusBar {{ color: {c['text_secondary']}; border-top: 1px solid {c['border']}; }}
    """
