"""Persistent D1 interface themes for the independent PPLD application."""
from dataclasses import dataclass
from enum import Enum

from PyQt6 import QtCore, QtGui, QtWidgets

try:
    from split_probe_designer.ui.theme_switch import ThemeToggleSwitch
except ModuleNotFoundError:  # Independent PPLD installation.
    from .theme_switch import ThemeToggleSwitch


class ThemeMode(str, Enum):
    LIGHT = 'light'
    DARK = 'dark'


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
THEME_SETTINGS_KEY = 'appearance/interface_theme'
LIGHT_TOKENS = {
    'window': '#F4F6F8', 'surface': '#FFFFFF', 'surface_alt': '#EEF2F6', 'surface_elevated': '#FFFFFF',
    'text': '#18212B', 'text_secondary': '#52606D', 'text_disabled': '#8A96A3', 'border': '#CBD3DC',
    'border_strong': '#718096', 'accent': '#1769AA', 'accent_text': '#FFFFFF', 'selection': '#D7E9F8',
    'selection_text': '#102A43', 'focus': '#2684C7', 'error': '#A12622', 'warning': '#8A5600',
    'success': '#236B3A', 'link': '#0F5F9E',
}
DARK_TOKENS = {
    'window': '#1B2026', 'surface': '#242A31', 'surface_alt': '#2D343D', 'surface_elevated': '#333B45',
    'text': '#EEF2F6', 'text_secondary': '#B7C0CA', 'text_disabled': '#77818D', 'border': '#414B56',
    'border_strong': '#7C8997', 'accent': '#75B9F0', 'accent_text': '#101820', 'selection': '#315779',
    'selection_text': '#F4F8FC', 'focus': '#8BC7F5', 'error': '#F29A94', 'warning': '#F1C26E',
    'success': '#86D39B', 'link': '#91CAF5',
}
THEMES = {'light': LIGHT_TOKENS, 'dark': DARK_TOKENS}


def normalized_theme(value):
    mode = str(value or '').strip().lower()
    return mode if mode in THEMES else 'light'


def saved_theme(settings):
    return normalized_theme(settings.value(THEME_SETTINGS_KEY, 'light', type=str))


def apply_design_system(app, settings=None):
    return apply_theme(app, saved_theme(settings or QtCore.QSettings()))


def apply_theme(app, mode, *, settings=None):
    normalized = normalized_theme(mode.value if isinstance(mode, ThemeMode) else mode)
    colors = THEMES[normalized]
    app.setStyle('Fusion')
    app.setProperty('ppldD1Design', True)
    app.setProperty('ppldD1BaseStyle', 'Fusion')
    app.setProperty('ppldInterfaceTheme', normalized)
    app.setPalette(_palette(colors))
    app.setStyleSheet(_stylesheet(colors))
    if settings is not None:
        settings.setValue(THEME_SETTINGS_KEY, normalized)
        settings.sync()
        if settings.status() != QtCore.QSettings.Status.NoError:
            raise OSError('Could not persist the PPLD interface theme')
    for widget in app.topLevelWidgets():
        widget.update()
    return normalized


def install_theme_menu(window, app, settings=None):
    store = settings or QtCore.QSettings()
    theme_menu = window.menuBar().addMenu('&View').addMenu('&Theme')
    group = QtGui.QActionGroup(window)
    group.setExclusive(True)
    active = normalized_theme(app.property('ppldInterfaceTheme'))
    actions = {}
    theme_switch = ThemeToggleSwitch(active, window)

    def select_theme(selected):
        normalized = apply_theme(app, selected, settings=store)
        actions[normalized].setChecked(True)
        theme_switch.set_theme(normalized)

    for mode, label in (('light', 'Light'), ('dark', 'Dark')):
        action = theme_menu.addAction(label)
        action.setCheckable(True)
        action.setChecked(mode == active)
        group.addAction(action)
        action.triggered.connect(lambda checked=False, selected=mode: select_theme(selected))
        actions[mode] = action
    theme_switch.themeSelected.connect(lambda selected: actions[selected].trigger())
    tabs = getattr(window, 'tabs', None)
    if isinstance(tabs, QtWidgets.QTabWidget):
        # Avoid the native QTabBar base line above the corner theme control;
        # the D1 pane and selected-tab borders remain responsible for framing.
        tabs.tabBar().setDrawBase(False)
        corner = QtWidgets.QWidget(tabs)
        corner.setFixedSize(ThemeToggleSwitch.TRACK_WIDTH + ThemeToggleSwitch.RIGHT_MARGIN, 30)
        corner_layout = QtWidgets.QHBoxLayout(corner)
        corner_layout.setContentsMargins(0, 3, ThemeToggleSwitch.RIGHT_MARGIN, 3)
        corner_layout.setSpacing(0)
        corner_layout.addWidget(theme_switch)
        tabs.setCornerWidget(corner, QtCore.Qt.Corner.TopRightCorner)
        window._d1_theme_switch_corner = corner
    window._d1_theme_action_group = group
    window._d1_theme_actions = actions
    window._d1_theme_switch = theme_switch
    return actions


def mark_card(widget):
    widget.setProperty('d1Card', True)


class CollapsibleCard(QtWidgets.QWidget):
    """Presentation-only card with an optionally persistent expanded state."""

    def __init__(self, title, *, summary='', settings=None, settings_key='', expanded=True, parent=None):
        super().__init__(parent)
        mark_card(self)
        self._settings_key = str(settings_key).strip()
        self._settings = settings or (QtCore.QSettings() if self._settings_key else None)
        outer = QtWidgets.QVBoxLayout(self)
        outer.setContentsMargins(METRICS.spacing_m, METRICS.spacing_s, METRICS.spacing_m, METRICS.spacing_m)
        outer.setSpacing(METRICS.spacing_s)
        self.toggle_button = QtWidgets.QToolButton()
        self.toggle_button.setProperty('d1CardToggle', True)
        self.toggle_button.setToolButtonStyle(QtCore.Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.toggle_button.setCheckable(True)
        self.toggle_button.setText(title)
        self.toggle_button.setSizePolicy(QtWidgets.QSizePolicy.Policy.Expanding, QtWidgets.QSizePolicy.Policy.Fixed)
        outer.addWidget(self.toggle_button)
        if summary:
            self.summary_label = QtWidgets.QLabel(summary)
            self.summary_label.setProperty('d1Secondary', True)
            self.summary_label.setWordWrap(True)
            outer.addWidget(self.summary_label)
        else:
            self.summary_label = None
        self.content = QtWidgets.QWidget()
        self.content_layout = QtWidgets.QVBoxLayout(self.content)
        self.content_layout.setContentsMargins(0, 0, 0, 0)
        self.content_layout.setSpacing(METRICS.spacing_s)
        outer.addWidget(self.content)
        stored = expanded
        if self._settings is not None and self._settings_key:
            stored = self._settings.value(self._settings_key, expanded, type=bool)
        self.toggle_button.toggled.connect(self.set_expanded)
        self.set_expanded(bool(stored))

    def is_expanded(self):
        return self.toggle_button.isChecked()

    def set_summary(self, summary):
        if self.summary_label is None:
            self.summary_label = QtWidgets.QLabel()
            self.summary_label.setProperty('d1Secondary', True)
            self.summary_label.setWordWrap(True)
            self.layout().insertWidget(1, self.summary_label)
        self.summary_label.setText(str(summary))

    def set_expanded(self, expanded):
        expanded = bool(expanded)
        self.toggle_button.blockSignals(True)
        self.toggle_button.setChecked(expanded)
        self.toggle_button.blockSignals(False)
        self.toggle_button.setArrowType(QtCore.Qt.ArrowType.DownArrow if expanded else QtCore.Qt.ArrowType.RightArrow)
        self.content.setVisible(expanded)
        if self._settings is not None and self._settings_key:
            self._settings.setValue(self._settings_key, expanded)
            self._settings.sync()


def _palette(c):
    palette = QtGui.QPalette()
    roles = {
        QtGui.QPalette.ColorRole.Window: 'window', QtGui.QPalette.ColorRole.WindowText: 'text',
        QtGui.QPalette.ColorRole.Base: 'surface', QtGui.QPalette.ColorRole.AlternateBase: 'surface_alt',
        QtGui.QPalette.ColorRole.ToolTipBase: 'surface_elevated', QtGui.QPalette.ColorRole.ToolTipText: 'text',
        QtGui.QPalette.ColorRole.Text: 'text', QtGui.QPalette.ColorRole.Button: 'surface',
        QtGui.QPalette.ColorRole.ButtonText: 'text', QtGui.QPalette.ColorRole.Highlight: 'selection',
        QtGui.QPalette.ColorRole.HighlightedText: 'selection_text', QtGui.QPalette.ColorRole.Link: 'link',
        QtGui.QPalette.ColorRole.PlaceholderText: 'text_secondary',
    }
    for role, token in roles.items():
        palette.setColor(role, QtGui.QColor(c[token]))
    for role in (QtGui.QPalette.ColorRole.WindowText, QtGui.QPalette.ColorRole.Text, QtGui.QPalette.ColorRole.ButtonText):
        palette.setColor(QtGui.QPalette.ColorGroup.Disabled, role, QtGui.QColor(c['text_disabled']))
    return palette


def _stylesheet(c):
    return f"""
        QMainWindow, QDialog {{ background: {c['window']}; color: {c['text']}; }}
        QWidget[d1Card="true"] {{ background: {c['surface']}; border: 1px solid {c['border']}; border-radius: {METRICS.surface_radius}px; }}
        QLabel[statusRole="warning"] {{ color: {c['warning']}; }} QLabel[statusRole="error"] {{ color: {c['error']}; }} QLabel[statusRole="success"] {{ color: {c['success']}; }}
        QPushButton, QToolButton {{ min-height: {METRICS.control_height}px; padding: 0 {METRICS.spacing_m}px; background: {c['surface']}; color: {c['text']}; border: 1px solid {c['border']}; border-radius: {METRICS.control_radius}px; }}
        QToolButton[d1CardToggle="true"] {{ border: 0; text-align: left; font-weight: 600; padding: 0; }}
        QPushButton:hover, QToolButton:hover {{ border-color: {c['border_strong']}; background: {c['surface_alt']}; }} QPushButton:disabled, QToolButton:disabled {{ color: {c['text_disabled']}; background: {c['surface_alt']}; }}
        QPushButton[actionRole="primary"] {{ background: {c['accent']}; color: {c['accent_text']}; border-color: {c['accent']}; font-weight: 600; }} QPushButton[actionRole="destructive"] {{ color: {c['error']}; }}
        QLineEdit, QComboBox, QAbstractSpinBox {{ min-height: {METRICS.control_height}px; }}
        QLineEdit, QPlainTextEdit, QTextEdit, QComboBox, QAbstractSpinBox {{ background: {c['surface']}; color: {c['text']}; border: 1px solid {c['border']}; border-radius: {METRICS.control_radius}px; }}
        QLineEdit, QComboBox, QAbstractSpinBox {{ padding: 0 {METRICS.spacing_s}px; }} QLineEdit:focus, QPlainTextEdit:focus, QTextEdit:focus, QComboBox:focus, QAbstractSpinBox:focus, QPushButton:focus {{ border: 2px solid {c['focus']}; }}
        QTabWidget::pane {{ border: 1px solid {c['border']}; background: {c['surface']}; }} QTabBar::tab {{ border: 0; padding: {METRICS.spacing_s}px {METRICS.spacing_l}px; color: {c['text_secondary']}; }} QTabBar::tab:selected {{ color: {c['accent']}; border-bottom: 2px solid {c['accent']}; font-weight: 600; }}
        QHeaderView::section {{ background: {c['surface_alt']}; color: {c['text_secondary']}; padding: {METRICS.spacing_s}px; border: 0; border-bottom: 1px solid {c['border']}; }} QTableView {{ gridline-color: {c['border']}; selection-background-color: {c['selection']}; selection-color: {c['selection_text']}; }}
        QToolTip, QMenu {{ background: {c['surface_elevated']}; color: {c['text']}; border: 1px solid {c['border_strong']}; }} QMenu::item:selected, QMenuBar::item:selected {{ background: {c['selection']}; color: {c['selection_text']}; }} QMenuBar {{ background: {c['window']}; color: {c['text']}; }}
    """
