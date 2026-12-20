from pathlib import Path
import tempfile
import unittest

from PyQt6 import QtCore, QtGui, QtWidgets

from probe_plate_layout.design_system import (
    CollapsibleCard, DARK_TOKENS, LIGHT_TOKENS, METRICS, THEME_SETTINGS_KEY,
    apply_design_system, apply_theme, install_theme_menu, mark_card,
)
from probe_plate_layout.domain_palettes import (
    PLATE_TARGET_COLORS, PUBLICATION_PLATE_PALETTE_V1, plate_display_palette,
)
from probe_plate_layout.placement import build_plan
from probe_plate_layout.gui import MainWindow
from .helpers import source


APP = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


class DesignSystemTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='ppld-theme-')
        self.addCleanup(self.tmp.cleanup)
        self.settings = QtCore.QSettings(
            str(Path(self.tmp.name) / 'settings.ini'), QtCore.QSettings.Format.IniFormat
        )
        apply_design_system(APP, self.settings)

    def tearDown(self):
        apply_theme(APP, 'light')

    def test_palette_metrics_and_card_contract(self):
        card = QtWidgets.QWidget()
        button = QtWidgets.QPushButton('Export', card)
        mark_card(card)
        card.show()
        APP.processEvents()
        self.addCleanup(card.close)
        self.assertEqual(APP.property('ppldD1BaseStyle'), 'Fusion')
        self.assertTrue(APP.property('ppldD1Design'))
        self.assertEqual(APP.palette().color(QtGui.QPalette.ColorRole.Window).name().upper(), LIGHT_TOKENS['window'])
        self.assertTrue(card.property('d1Card'))
        self.assertGreaterEqual(button.minimumSizeHint().height(), METRICS.control_height)

    def test_theme_menu_persistence_and_restart(self):
        window = QtWidgets.QMainWindow()
        self.addCleanup(window.close)
        actions = install_theme_menu(window, APP, self.settings)
        actions['dark'].trigger()
        APP.processEvents()
        self.assertEqual(APP.property('ppldInterfaceTheme'), 'dark')
        self.assertEqual(self.settings.value(THEME_SETTINGS_KEY), 'dark')
        self.assertEqual(APP.palette().color(QtGui.QPalette.ColorRole.Window).name().upper(), DARK_TOKENS['window'])
        apply_theme(APP, 'light')
        self.assertEqual(apply_design_system(APP, self.settings), 'dark')

    def test_plate_domain_and_publication_palettes_are_independent(self):
        self.assertEqual(len(PLATE_TARGET_COLORS), 10)
        self.assertNotEqual(plate_display_palette('light')['empty'], plate_display_palette('dark')['empty'])
        fixed = dict(PUBLICATION_PLATE_PALETTE_V1)
        apply_theme(APP, 'dark')
        self.assertEqual(dict(PUBLICATION_PLATE_PALETTE_V1), fixed)
        self.assertEqual(fixed['version'], 'PPLD_PUBLICATION_PLATE_PALETTE_V1')

    def test_theme_switch_does_not_change_plate_assignments(self):
        item = source(Path(self.tmp.name), ['A', 'B', 'C'], 'theme.fa')
        before = build_plan([item]).assignments
        apply_theme(APP, 'dark')
        after = build_plan([item]).assignments
        self.assertEqual(before, after)

    def test_v04_vertical_workspace_and_theme_preserve_state(self):
        with tempfile.TemporaryDirectory() as tmp:
            window = MainWindow(Path(tmp) / "history.sqlite3")
            try:
                window.show()
                window.resize(1300, 800)
                APP.processEvents()
                self.assertEqual(window.workspace_splitter.orientation(), QtCore.Qt.Orientation.Vertical)
                window.resize(900, 700)
                APP.processEvents()
                self.assertEqual(window.workspace_splitter.orientation(), QtCore.Qt.Orientation.Vertical)
                window.tabs.setCurrentIndex(1)
                before = window.workspace_splitter.sizes()
                orientation = window.orientation.currentIndex()
                apply_theme(APP, "dark")
                self.assertEqual(window.tabs.currentIndex(), 1)
                self.assertEqual(window.workspace_splitter.sizes(), before)
                self.assertEqual(window.orientation.currentIndex(), orientation)
            finally:
                window.close()

    def test_v04_layout_has_no_clipped_buttons_in_light_and_dark(self):
        with tempfile.TemporaryDirectory() as tmp:
            window = MainWindow(Path(tmp) / "history.sqlite3")
            try:
                window.resize(1360, 920)
                window.show()
                for theme in ("light", "dark"):
                    apply_theme(APP, theme)
                    for tab_index in range(window.tabs.count()):
                        window.tabs.setCurrentIndex(tab_index)
                        APP.processEvents()
                        failures = []
                        for button in window.findChildren(QtWidgets.QPushButton):
                            if not button.isVisible() or not button.text():
                                continue
                            required = button.fontMetrics().horizontalAdvance(button.text()) + 16
                            if button.width() < required:
                                failures.append((button.text(), button.width(), required))
                        self.assertEqual(failures, [], f"{theme} clipped buttons: {failures}")
                self.assertEqual(
                    window.workspace_splitter.orientation(), QtCore.Qt.Orientation.Vertical
                )
            finally:
                window.close()

    def test_workspace_sizing_protects_plate_and_history_details(self):
        with tempfile.TemporaryDirectory() as tmp:
            window = MainWindow(Path(tmp) / "history.sqlite3")
            try:
                window.resize(1024, 768)
                window.show()
                APP.processEvents()
                lower = window.workspace_splitter.widget(1)
                self.assertGreaterEqual(
                    window.workspace_splitter.sizes()[1], lower.minimumSizeHint().height()
                )
                self.assertGreaterEqual(window.details.height(), window.details.minimumHeight())
                self.assertGreaterEqual(
                    window.details.minimumHeight(),
                    window.details.fontMetrics().lineSpacing() * 4,
                )
                window.workspace_splitter.setSizes([10_000, 1])
                APP.processEvents()
                self.assertGreaterEqual(
                    window.workspace_splitter.sizes()[1], lower.minimumSizeHint().height()
                )
                window.tabs.setCurrentIndex(1)
                APP.processEvents()
                self.assertGreaterEqual(
                    window.history_details.height(), window.history_details.minimumHeight()
                )
                before = window.workspace_splitter.sizes()
                apply_theme(APP, "dark")
                APP.processEvents()
                self.assertEqual(window.workspace_splitter.sizes(), before)
            finally:
                window.close()

    def test_theme_toggle_is_accessible_and_in_tab_corner(self):
        old_organization = APP.organizationName()
        old_application = APP.applicationName()
        old_format = QtCore.QSettings.defaultFormat()
        APP.setOrganizationName("PPLD-R3-Tests")
        APP.setApplicationName("PPLD-R3-Tests")
        with tempfile.TemporaryDirectory() as tmp:
            QtCore.QSettings.setDefaultFormat(QtCore.QSettings.Format.IniFormat)
            QtCore.QSettings.setPath(
                QtCore.QSettings.Format.IniFormat,
                QtCore.QSettings.Scope.UserScope,
                tmp,
            )
            window = MainWindow(Path(tmp) / "history.sqlite3")
            try:
                switch = window._d1_theme_switch
                self.assertIs(
                    window.tabs.cornerWidget(QtCore.Qt.Corner.TopRightCorner),
                    window._d1_theme_switch_corner,
                )
                self.assertFalse(window.tabs.tabBar().drawBase())
                self.assertIs(switch.parent(), window._d1_theme_switch_corner)
                self.assertIsInstance(switch, QtWidgets.QAbstractButton)
                self.assertEqual(switch.size(), QtCore.QSize(44, 24))
                self.assertEqual(switch.text(), "")
                self.assertEqual(switch.toolTip(), "Switch to dark mode")
                self.assertEqual(switch.accessibleName(), "Color theme")
                before = window.workspace_splitter.sizes()
                window.tabs.setCurrentIndex(1)
                switch.click()
                APP.processEvents()
                self.assertEqual(window.tabs.currentIndex(), 1)
                self.assertEqual(window.workspace_splitter.sizes(), before)
                self.assertEqual(switch.theme(), "dark")
                self.assertEqual(switch.toolTip(), "Switch to light mode")
            finally:
                window.close()
                APP.setOrganizationName(old_organization)
                APP.setApplicationName(old_application)
                QtCore.QSettings.setDefaultFormat(old_format)

    def test_collapsible_card_persists_only_presentation_state(self):
        card = CollapsibleCard(
            'Plate settings', settings=self.settings, settings_key='cards/plate_settings'
        )
        card.content_layout.addWidget(QtWidgets.QLabel('Operational controls'))
        card.set_expanded(False)
        self.assertFalse(card.is_expanded())
        card.close()
        restored = CollapsibleCard(
            'Plate settings', settings=self.settings, settings_key='cards/plate_settings'
        )
        self.addCleanup(restored.close)
        self.assertFalse(restored.is_expanded())


if __name__ == '__main__':
    unittest.main()
