"""D1 interface themes for the SPD Qt shell.

Application chrome is separate from scientific, probe, QC, and publication
colours, which are defined in ``domain_palettes``.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from PyQt6 import QtCore, QtGui, QtWidgets


class ThemeMode(str, Enum):
    LIGHT = "light"
    DARK = "dark"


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
THEME_SETTINGS_KEY = "appearance/interface_theme"

LIGHT_TOKENS = {
    "window": "#F4F6F8", "surface": "#FFFFFF", "surface_alt": "#EEF2F6",
    "surface_elevated": "#FFFFFF", "text": "#18212B", "text_secondary": "#52606D",
    "text_disabled": "#8A96A3", "border": "#CBD3DC", "border_strong": "#718096",
    "accent": "#1769AA", "accent_text": "#FFFFFF", "selection": "#D7E9F8",
    "selection_text": "#102A43", "focus": "#2684C7", "success": "#236B3A",
    "success_bg": "#E4F3E8", "warning": "#8A5600", "warning_bg": "#FFF0D3",
    "error": "#A12622", "error_bg": "#FBE6E5", "link": "#0F5F9E",
}

DARK_TOKENS = {
    "window": "#1B2026", "surface": "#242A31", "surface_alt": "#2D343D",
    "surface_elevated": "#333B45", "text": "#EEF2F6", "text_secondary": "#B7C0CA",
    "text_disabled": "#77818D", "border": "#414B56", "border_strong": "#7C8997",
    "accent": "#75B9F0", "accent_text": "#101820", "selection": "#315779",
    "selection_text": "#F4F8FC", "focus": "#8BC7F5", "success": "#86D39B",
    "success_bg": "#203B29", "warning": "#F1C26E", "warning_bg": "#44351E",
    "error": "#F29A94", "error_bg": "#472724", "link": "#91CAF5",
}
THEMES = {ThemeMode.LIGHT.value: LIGHT_TOKENS, ThemeMode.DARK.value: DARK_TOKENS}


def normalized_theme(value: object) -> str:
    mode = str(value or "").strip().lower()
    return mode if mode in THEMES else ThemeMode.LIGHT.value


def saved_theme(settings: QtCore.QSettings) -> str:
    return normalized_theme(settings.value(THEME_SETTINGS_KEY, ThemeMode.LIGHT.value, type=str))


def apply_design_system(app: QtWidgets.QApplication, settings: QtCore.QSettings | None = None) -> str:
    """Apply the saved D1 interface theme and return its normalized name."""
    return apply_theme(app, saved_theme(settings or QtCore.QSettings()))


def apply_theme(
    app: QtWidgets.QApplication,
    mode: str | ThemeMode,
    *,
    settings: QtCore.QSettings | None = None,
) -> str:
    normalized = normalized_theme(mode.value if isinstance(mode, ThemeMode) else mode)
    tokens = THEMES[normalized]
    app.setStyle("Fusion")
    app.setProperty("spdD1Design", True)
    app.setProperty("spdD1BaseStyle", "Fusion")
    app.setProperty("spdInterfaceTheme", normalized)
    app.setPalette(_palette(tokens))
    app.setStyleSheet(_stylesheet(tokens))
    if settings is not None:
        settings.setValue(THEME_SETTINGS_KEY, normalized)
        settings.sync()
        if settings.status() != QtCore.QSettings.Status.NoError:
            raise OSError("Could not persist the SPD interface theme")
    for widget in app.topLevelWidgets():
        widget.update()
    return normalized


def install_theme_menu(
    window: QtWidgets.QMainWindow,
    app: QtWidgets.QApplication,
    settings: QtCore.QSettings | None = None,
) -> dict[str, QtGui.QAction]:
    store = settings or QtCore.QSettings()
    theme_menu = window.menuBar().addMenu("&View").addMenu("&Theme")
    group = QtGui.QActionGroup(window)
    group.setExclusive(True)
    actions: dict[str, QtGui.QAction] = {}
    active = normalized_theme(app.property("spdInterfaceTheme"))
    for mode, label in (("light", "Light"), ("dark", "Dark")):
        action = theme_menu.addAction(label)
        action.setCheckable(True)
        action.setChecked(mode == active)
        action.setData(mode)
        group.addAction(action)
        action.triggered.connect(lambda checked=False, selected=mode: apply_theme(app, selected, settings=store))
        actions[mode] = action
    window._d1_theme_action_group = group
    window._d1_theme_actions = actions
    return actions


def mark_card(widget: QtWidgets.QWidget, *, elevated: bool = False) -> None:
    widget.setProperty("d1Card", True)
    widget.setProperty("d1Elevated", elevated)


def _palette(tokens: dict[str, str]) -> QtGui.QPalette:
    palette = QtGui.QPalette()
    roles = {
        QtGui.QPalette.ColorRole.Window: "window", QtGui.QPalette.ColorRole.WindowText: "text",
        QtGui.QPalette.ColorRole.Base: "surface", QtGui.QPalette.ColorRole.AlternateBase: "surface_alt",
        QtGui.QPalette.ColorRole.ToolTipBase: "surface_elevated", QtGui.QPalette.ColorRole.ToolTipText: "text",
        QtGui.QPalette.ColorRole.Text: "text", QtGui.QPalette.ColorRole.Button: "surface",
        QtGui.QPalette.ColorRole.ButtonText: "text", QtGui.QPalette.ColorRole.Highlight: "selection",
        QtGui.QPalette.ColorRole.HighlightedText: "selection_text", QtGui.QPalette.ColorRole.Link: "link",
        QtGui.QPalette.ColorRole.PlaceholderText: "text_secondary",
    }
    for role, token in roles.items():
        palette.setColor(role, QtGui.QColor(tokens[token]))
    for role in (QtGui.QPalette.ColorRole.WindowText, QtGui.QPalette.ColorRole.Text, QtGui.QPalette.ColorRole.ButtonText):
        palette.setColor(QtGui.QPalette.ColorGroup.Disabled, role, QtGui.QColor(tokens["text_disabled"]))
    return palette


def _stylesheet(c: dict[str, str]) -> str:
    return f"""
        QMainWindow, QDialog {{ background: {c['window']}; color: {c['text']}; }}
        QWidget[d1Card="true"] {{ background: {c['surface']}; border: 1px solid {c['border']}; border-radius: {METRICS.surface_radius}px; }}
        QLabel[d1Heading="true"] {{ font-size: 15px; font-weight: 600; color: {c['text']}; }}
        QLabel[d1Secondary="true"] {{ color: {c['text_secondary']}; }}
        QLabel[statusRole="success"] {{ color: {c['success']}; }} QLabel[statusRole="warning"] {{ color: {c['warning']}; }} QLabel[statusRole="error"] {{ color: {c['error']}; }}
        QPushButton, QToolButton {{ min-height: {METRICS.control_height}px; padding: 0 {METRICS.spacing_m}px; background: {c['surface']}; color: {c['text']}; border: 1px solid {c['border']}; border-radius: {METRICS.control_radius}px; }}
        QPushButton:hover, QToolButton:hover {{ border-color: {c['border_strong']}; background: {c['surface_alt']}; }}
        QPushButton:pressed, QToolButton:pressed {{ border-color: {c['accent']}; }}
        QPushButton:disabled, QToolButton:disabled {{ color: {c['text_disabled']}; background: {c['surface_alt']}; }}
        QPushButton[actionRole="primary"] {{ background: {c['accent']}; color: {c['accent_text']}; border-color: {c['accent']}; font-weight: 600; }} QPushButton[actionRole="destructive"] {{ color: {c['error']}; }}
        QLineEdit, QPlainTextEdit, QTextEdit, QComboBox, QAbstractSpinBox {{ min-height: {METRICS.control_height}px; background: {c['surface']}; color: {c['text']}; border: 1px solid {c['border']}; border-radius: {METRICS.control_radius}px; }}
        QLineEdit, QComboBox, QAbstractSpinBox {{ padding: 0 {METRICS.spacing_s}px; }}
        QLineEdit:focus, QPlainTextEdit:focus, QTextEdit:focus, QComboBox:focus, QAbstractSpinBox:focus, QPushButton:focus, QToolButton:focus {{ border: 2px solid {c['focus']}; }}
        QGroupBox {{ background: {c['surface']}; border: 1px solid {c['border']}; border-radius: {METRICS.surface_radius}px; margin-top: {METRICS.spacing_m}px; padding-top: {METRICS.spacing_s}px; }}
        QGroupBox::title {{ subcontrol-origin: margin; left: {METRICS.spacing_m}px; padding: 0 {METRICS.spacing_xs}px; font-weight: 600; }}
        QTabWidget::pane {{ border: 1px solid {c['border']}; background: {c['surface']}; }} QTabBar::tab {{ padding: {METRICS.spacing_s}px {METRICS.spacing_l}px; color: {c['text_secondary']}; }} QTabBar::tab:selected {{ color: {c['accent']}; border-bottom: 2px solid {c['accent']}; font-weight: 600; }}
        QHeaderView::section {{ background: {c['surface_alt']}; color: {c['text_secondary']}; padding: {METRICS.spacing_s}px; border: 0; border-bottom: 1px solid {c['border']}; }}
        QTableView {{ gridline-color: {c['border']}; selection-background-color: {c['selection']}; selection-color: {c['selection_text']}; }}
        QProgressBar {{ border: 1px solid {c['border']}; border-radius: {METRICS.control_radius}px; text-align: center; }} QProgressBar::chunk {{ background: {c['accent']}; border-radius: {METRICS.control_radius - 1}px; }}
        QToolTip, QMenu {{ background: {c['surface_elevated']}; color: {c['text']}; border: 1px solid {c['border_strong']}; }} QMenu::item:selected, QMenuBar::item:selected {{ background: {c['selection']}; color: {c['selection_text']}; }} QMenuBar {{ background: {c['window']}; color: {c['text']}; }}
    """
