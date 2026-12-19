from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from PyQt6 import QtCore, QtGui, QtWidgets, QtSvg

from split_probe_designer.ui.design_system import (
    DARK_TOKENS,
    LIGHT_TOKENS,
    METRICS,
    THEME_SETTINGS_KEY,
    apply_design_system,
    apply_theme,
    install_theme_menu,
    mark_card,
)
from split_probe_designer.ui.domain_palettes import (
    PUBLICATION_PALETTE_V1,
    probe_palette,
    qc_palette,
    scientific_plot_palette,
)
from split_probe_designer.ui.widgets.results_base_viewer_widget import ResultsBaseViewerWidget


APP = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


class D1DesignSystemTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="spd-theme-")
        self.addCleanup(self.tmp.cleanup)
        self.settings = QtCore.QSettings(
            str(Path(self.tmp.name) / "settings.ini"), QtCore.QSettings.Format.IniFormat
        )
        apply_design_system(APP, self.settings)

    def tearDown(self) -> None:
        apply_theme(APP, "light")

    def test_fusion_palette_and_semantic_properties(self) -> None:
        self.assertEqual(APP.property("spdD1BaseStyle"), "Fusion")
        self.assertTrue(APP.property("spdD1Design"))
        self.assertEqual(APP.property("spdInterfaceTheme"), "light")
        self.assertEqual(APP.palette().color(QtGui.QPalette.ColorRole.Window).name().upper(), LIGHT_TOKENS["window"])

    def test_card_and_control_contract(self) -> None:
        card = QtWidgets.QWidget()
        button = QtWidgets.QPushButton("Run", card)
        mark_card(card, elevated=True)
        card.show()
        APP.processEvents()
        self.addCleanup(card.close)
        self.assertTrue(card.property("d1Card"))
        self.assertTrue(card.property("d1Elevated"))
        self.assertGreaterEqual(button.minimumSizeHint().height(), METRICS.control_height)

    def test_light_dark_switch_menu_persistence_and_restart(self) -> None:
        window = QtWidgets.QMainWindow()
        self.addCleanup(window.close)
        actions = install_theme_menu(window, APP, self.settings)
        actions["dark"].trigger()
        APP.processEvents()
        self.assertEqual(APP.property("spdInterfaceTheme"), "dark")
        self.assertEqual(self.settings.value(THEME_SETTINGS_KEY), "dark")
        self.assertEqual(APP.palette().color(QtGui.QPalette.ColorRole.Window).name().upper(), DARK_TOKENS["window"])
        apply_theme(APP, "light")
        self.assertEqual(apply_design_system(APP, self.settings), "dark")

    def test_interface_and_domain_palettes_are_separate(self) -> None:
        interface_roles = set(LIGHT_TOKENS)
        for palette in (probe_palette("light"), qc_palette("light"), scientific_plot_palette("light")):
            self.assertNotEqual(interface_roles, set(palette))
        self.assertEqual(PUBLICATION_PALETTE_V1["version"], "SPD_PUBLICATION_PALETTE_V1")
        publication_before = dict(PUBLICATION_PALETTE_V1)
        apply_theme(APP, "dark")
        self.assertEqual(dict(PUBLICATION_PALETTE_V1), publication_before)
        self.assertEqual(probe_palette("light")["p1"], probe_palette("light")["p1"])
        self.assertNotEqual(probe_palette("light")["p1"], probe_palette("dark")["p1"])

    def test_publication_svg_bytes_are_theme_invariant(self) -> None:
        widget = ResultsBaseViewerWidget()
        widget.resize(1100, 360)
        widget.set_payload({
            "candidate_id": "THEME-INVARIANT", "target_id": "T", "target_display": "Target",
            "target_window_seq_rna": "ACGUACGUACGUACGUACGU", "target_window_start_1based": 1,
            "target_window_end_1based": 20, "p1_arm_target_start": 1, "p1_arm_target_end": 4,
            "p2_arm_target_start": 17, "p2_arm_target_end": 20, "p1_arm_seq_dna": "ACGT",
            "p2_arm_seq_dna": "ACGT", "p1_spacer_seq_dna": "tt", "p2_spacer_seq_dna": "tt",
            "p1_adapter_seq_dna": "AAAA", "p2_adapter_seq_dna": "CCCC",
        })
        self.addCleanup(widget.close)

        def render(path: Path) -> bytes:
            generator = QtSvg.QSvgGenerator()
            generator.setFileName(str(path))
            generator.setSize(widget.size())
            generator.setViewBox(widget.rect())
            generator.setTitle("Theme invariance")
            painter = QtGui.QPainter(generator)
            widget.paint_to(painter, publication=True)
            painter.end()
            return path.read_bytes()

        apply_theme(APP, "light")
        light = render(Path(self.tmp.name) / "light.svg")
        apply_theme(APP, "dark")
        dark = render(Path(self.tmp.name) / "dark.svg")
        self.assertEqual(light, dark)


if __name__ == "__main__":
    unittest.main()
