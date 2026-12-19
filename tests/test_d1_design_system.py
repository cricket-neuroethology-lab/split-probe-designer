from __future__ import annotations

import unittest

from PyQt6 import QtGui, QtWidgets

from split_probe_designer.ui.design_system import LIGHT_TOKENS, METRICS, apply_design_system, mark_card


APP = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


class D1DesignSystemTests(unittest.TestCase):
    def setUp(self) -> None:
        apply_design_system(APP)

    def test_fusion_palette_and_semantic_properties(self) -> None:
        self.assertEqual(APP.property("spdD1BaseStyle"), "Fusion")
        self.assertTrue(APP.property("spdD1Design"))
        self.assertEqual(APP.property("spdInterfaceTheme"), "light")
        self.assertEqual(
            APP.palette().color(QtGui.QPalette.ColorRole.Window).name().upper(),
            LIGHT_TOKENS["window"],
        )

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

    def test_design_system_contains_no_scientific_roles(self) -> None:
        forbidden = {"probe", "plate", "candidate", "threshold", "publication"}
        self.assertTrue(forbidden.isdisjoint(LIGHT_TOKENS))


if __name__ == "__main__":
    unittest.main()
