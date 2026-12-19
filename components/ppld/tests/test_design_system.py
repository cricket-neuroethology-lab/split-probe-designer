import unittest

from PyQt6 import QtGui, QtWidgets

from probe_plate_layout.design_system import LIGHT_TOKENS, METRICS, apply_design_system, mark_card


APP = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


class DesignSystemTests(unittest.TestCase):
    def setUp(self):
        apply_design_system(APP)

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

    def test_application_palette_excludes_plate_roles(self):
        self.assertNotIn('plate', LIGHT_TOKENS)
        self.assertNotIn('well', LIGHT_TOKENS)


if __name__ == '__main__':
    unittest.main()
