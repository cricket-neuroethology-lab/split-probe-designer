from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PyQt6 import QtCore, QtGui, QtWidgets

from split_probe_designer.main_window import MainWindow
from split_probe_designer.ui.design_system import apply_theme, install_theme_menu
from split_probe_designer.ui.theme_switch import ThemeToggleSwitch


class ThemeSwitchR3Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_capsule_geometry_and_mode_specific_knob_contract(self) -> None:
        switch = ThemeToggleSwitch("light")
        self.addCleanup(switch.close)
        self.assertIsInstance(switch, QtWidgets.QAbstractButton)
        self.assertEqual(switch.TRACK_WIDTH, 44)
        self.assertEqual(switch.TRACK_HEIGHT, 24)
        self.assertEqual(switch.KNOB_DIAMETER, 18)
        self.assertEqual(switch.INNER_PADDING, 3)
        self.assertEqual(switch.size(), QtCore.QSize(44, 24))

    def test_single_toggle_is_accessible_keyboard_operable_and_contextual(self) -> None:
        switch = ThemeToggleSwitch("light")
        self.addCleanup(switch.close)
        self.assertEqual(switch.text(), "")
        self.assertEqual(switch.accessibleName(), "Color theme")
        self.assertEqual(switch.toolTip(), "Switch to dark mode")
        self.assertEqual(switch.focusPolicy(), QtCore.Qt.FocusPolicy.StrongFocus)
        switch.click()
        self.assertEqual(switch.theme(), "dark")
        self.assertEqual(switch.toolTip(), "Switch to light mode")
        event = QtGui.QKeyEvent(
            QtCore.QEvent.Type.KeyPress,
            QtCore.Qt.Key.Key_Return,
            QtCore.Qt.KeyboardModifier.NoModifier,
        )
        self.app.sendEvent(switch, event)
        self.assertEqual(switch.theme(), "light")

    def test_switch_uses_existing_theme_contract_and_preserves_tab_state(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            settings = QtCore.QSettings(str(Path(tmp) / "theme.ini"), QtCore.QSettings.Format.IniFormat)
            window = QtWidgets.QMainWindow()
            tabs = QtWidgets.QTabWidget(window)
            tabs.addTab(QtWidgets.QWidget(), "First")
            tabs.addTab(QtWidgets.QWidget(), "Second")
            tabs.setCurrentIndex(1)
            window._tab_widget = tabs
            window.setCentralWidget(tabs)
            apply_theme(self.app, "light")
            install_theme_menu(window, self.app, settings)
            self.addCleanup(window.close)
            switch = window._d1_theme_switch
            self.assertIs(
                tabs.cornerWidget(QtCore.Qt.Corner.TopRightCorner),
                window._d1_theme_switch_corner,
            )
            self.assertFalse(tabs.tabBar().drawBase())
            self.assertIs(switch.parent(), window._d1_theme_switch_corner)
            switch.click()
            self.app.processEvents()
            self.assertEqual(self.app.property("spdInterfaceTheme"), "dark")
            self.assertEqual(settings.value("appearance/interface_theme"), "dark")
            self.assertEqual(tabs.currentIndex(), 1)

    def test_spd_main_window_places_switch_without_layout_restructure(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, patch.dict(
            os.environ,
            {
                "SPLIT_PROBE_DESIGNER_ISOLATION": "1",
                "SPLIT_PROBE_DESIGNER_DATA_ROOT": tmp,
            },
        ):
            window = MainWindow()
            self.addCleanup(window.close)
            self.assertIs(
                window._tab_widget.cornerWidget(QtCore.Qt.Corner.TopRightCorner),
                window._d1_theme_switch_corner,
            )
            self.assertFalse(window._tab_widget.tabBar().drawBase())
            self.assertIs(window._d1_theme_switch.parent(), window._d1_theme_switch_corner)
            self.assertEqual(window._tab_widget.count(), 3)

    def test_integrated_ppld_uses_the_shared_component(self) -> None:
        from probe_plate_layout.design_system import ThemeToggleSwitch as PpldSwitch

        self.assertIs(PpldSwitch, ThemeToggleSwitch)


if __name__ == "__main__":
    unittest.main()
