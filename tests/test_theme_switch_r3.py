from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PyQt6 import QtCore, QtWidgets

from split_probe_designer.main_window import MainWindow
from split_probe_designer.ui.design_system import apply_theme, install_theme_menu
from split_probe_designer.ui.theme_switch import ThemeSegmentedSwitch


class ThemeSwitchR3Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_vector_icons_are_invariant_across_interface_themes(self) -> None:
        switch = ThemeSegmentedSwitch("light")
        self.addCleanup(switch.close)
        apply_theme(self.app, "light")
        light_colors = {
            mode: switch.button(mode).circle_colors() for mode in ("light", "dark")
        }
        apply_theme(self.app, "dark")
        dark_colors = {
            mode: switch.button(mode).circle_colors() for mode in ("light", "dark")
        }
        self.assertEqual(light_colors, dark_colors)
        self.assertEqual(light_colors["light"], ("#FFFFFF", "#000000"))
        self.assertEqual(light_colors["dark"], ("#000000", "#FFFFFF"))

    def test_icon_only_segments_are_accessible_and_exclusive(self) -> None:
        switch = ThemeSegmentedSwitch("light")
        self.addCleanup(switch.close)
        self.assertEqual(switch.size(), QtCore.QSize(64, 30))
        for mode, name in (("light", "Light mode"), ("dark", "Dark mode")):
            button = switch.button(mode)
            self.assertEqual(button.text(), "")
            self.assertEqual(button.size(), QtCore.QSize(30, 28))
            self.assertEqual(button.toolTip(), name)
            self.assertEqual(button.accessibleName(), name)
            self.assertEqual(button.focusPolicy(), QtCore.Qt.FocusPolicy.StrongFocus)
        switch.button("dark").click()
        self.assertEqual(switch.theme(), "dark")
        self.assertFalse(switch.button("light").isChecked())
        self.assertTrue(switch.button("dark").isChecked())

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
            self.assertIs(tabs.cornerWidget(QtCore.Qt.Corner.TopRightCorner), switch)
            switch.button("dark").click()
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
                window._d1_theme_switch,
            )
            self.assertEqual(window._tab_widget.count(), 3)

    def test_integrated_ppld_uses_the_shared_component(self) -> None:
        from probe_plate_layout.design_system import ThemeSegmentedSwitch as PpldSwitch

        self.assertIs(PpldSwitch, ThemeSegmentedSwitch)


if __name__ == "__main__":
    unittest.main()
