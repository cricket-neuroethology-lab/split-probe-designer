from dataclasses import replace
from pathlib import Path
import itertools
import tempfile
import unittest

from PyQt6.QtCore import QEvent, QPoint, QPointF, Qt
from PyQt6.QtTest import QTest
from PyQt6.QtGui import QColor, QMouseEvent, QPalette
from PyQt6.QtWidgets import QApplication

from probe_plate_layout.gui import MainWindow
from probe_plate_layout.models import ContractError, PlacementPolicy
from probe_plate_layout.placement import build_plan
from probe_plate_layout.viewer import PlateViewer, block_segments, source_target_color
from .helpers import source


APP = QApplication.instance() or QApplication([])


class ViewerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="ppld-viewer-")
        self.root = Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)

    @staticmethod
    def send_native_hover(widget, point):
        """Deliver a Qt mouse event without relying on Cocoa cursor injection."""
        local = QPointF(point)
        global_position = QPointF(widget.mapToGlobal(point))
        event = QMouseEvent(
            QEvent.Type.MouseMove,
            local,
            global_position,
            Qt.MouseButton.NoButton,
            Qt.MouseButton.NoButton,
            Qt.KeyboardModifier.NoModifier,
        )
        QApplication.sendEvent(widget, event)

    def viewer(self, plan, plate="Plate_01", selected=None):
        widget = PlateViewer()
        widget.resize(1100, 520)
        widget.set_layout(plan, plate, selected)
        widget.show()
        APP.processEvents()
        self.addCleanup(widget.close)
        return widget

    def test_circular_render_p1_p2_empty_resize_and_all_occupied(self):
        src = source(self.root, ["A"] * 48)
        plan = build_plan([src])
        view = self.viewer(plan)
        self.assertEqual(len(view._assignments), 96)
        self.assertEqual(view.assignment_at(0, 0).side, "P1")
        self.assertEqual(view.assignment_at(1, 0).side, "P2")
        image = view.grab().toImage()
        self.assertFalse(image.isNull())
        for size in [(640, 330), (1500, 700)]:
            view.resize(*size)
            APP.processEvents()
            _, _, width, height, radius = view._geometry()
            self.assertLess(radius * 2, min(width, height))
        sparse = self.viewer(build_plan([source(self.root, ["B"], "sparse.fa")]))
        self.assertIsNone(sparse.assignment_at(7, 11))

    def test_target_colors_are_source_scoped_stable_and_navigation_independent(self):
        one = source(self.root, ["SAME"] * 49, "one.fa")
        two = source(self.root, ["SAME"], "two.fa")
        plan = build_plan([one, two])
        view = self.viewer(plan)
        first = view.color_for(one.instance_id, "SAME").name()
        second = view.color_for(two.instance_id, "SAME").name()
        self.assertNotEqual(first, second)
        view.set_layout(plan, "Plate_02", one.instance_id)
        self.assertEqual(view.color_for(one.instance_id, "SAME").name(), first)
        self.assertEqual(source_target_color("x", "y").name(), source_target_color("x", "y").name())

    def test_many_target_colors_and_dark_theme_render(self):
        src = source(self.root, [f"Target-{index}" for index in range(24)], "many.fa")
        plan = build_plan([src], PlacementPolicy("Horizontal", "Continuous", "Allow"))
        view = self.viewer(plan)
        colors = {view.color_for(src.instance_id, f"Target-{index}").name() for index in range(24)}
        self.assertEqual(len(colors), 24)
        palette = view.palette()
        palette.setColor(QPalette.ColorRole.Base, QColor("#1f1f1f"))
        palette.setColor(QPalette.ColorRole.WindowText, QColor("#f5f5f5"))
        view.setPalette(palette)
        self.assertGreater(view.display_color_for(src.instance_id, "Target-0").lightness(), 90)
        self.assertFalse(view.grab().isNull())

    def test_segments_split_actual_boundaries_horizontal_and_vertical(self):
        src = source(self.root, ["A", "A", "B", "A"], "runs.fa")
        horizontal = build_plan([src], PlacementPolicy("Horizontal", "Continuous", "Allow"))
        segments = block_segments(horizontal.assignments, "Horizontal")
        self.assertEqual([(s.target, s.start, s.end) for s in segments], [("A", 0, 1), ("B", 2, 2), ("A", 3, 3)])
        vertical = build_plan([src], PlacementPolicy("Vertical", "Continuous", "Allow"))
        segments = block_segments(vertical.assignments, "Vertical")
        self.assertEqual([(s.target, s.start, s.end) for s in segments], [("A", 0, 1), ("B", 2, 2), ("A", 3, 3)])

    def test_hover_p1_p2_pair_empty_summary_and_leave(self):
        window = MainWindow(history_path=self.root / 'history-hover.sqlite3')
        window.resize(1300, 900)
        window.show()
        window.raise_()
        window.activateWindow()
        self.assertTrue(QTest.qWaitForWindowExposed(window, 1000))
        window.timer.stop()
        self.addCleanup(window.close)
        src = source(self.root, ["Target"], "hover.fa")
        window.import_paths([src.path])
        APP.processEvents()
        window.plate._set_hover("A1")
        APP.processEvents()
        self.assertEqual(window.plate.hovered_well, "A1")
        self.assertEqual(window.plate.paired_well, "B1")
        details = window.details.toPlainText()
        for text in ["Plate: Plate_01", "Well: A1", "Source FASTA: hover.fa", "Target: Target",
                     "Pair ID:", "Arm: P1", "Original Name:", "Output Name:",
                     "Complete synthesized sequence: aaCG", "Sequence length: 4"]:
            self.assertIn(text, details)
        center = window.plate._center(1, 0)
        self.send_native_hover(window.plate, QPoint(round(center.x()), round(center.y())))
        APP.processEvents()
        self.assertIn("Arm: P2", window.details.toPlainText())
        center = window.plate._center(7, 11)
        self.send_native_hover(window.plate, QPoint(round(center.x()), round(center.y())))
        APP.processEvents()
        self.assertIn("Status: Empty", window.details.toPlainText())
        window.plate.leaveEvent(QEvent(QEvent.Type.Leave))
        self.assertIsNone(window.plate.hovered_well)

    def test_selection_navigation_reorder_recompute_duplicate_and_removal(self):
        window = MainWindow(history_path=self.root / 'history-reorder.sqlite3')
        window.show()
        window.timer.stop()
        self.addCleanup(window.close)
        first = source(self.root, ["A"] * 49, "first.fa")
        second = source(self.root, ["B"], "second.fa")
        window.alert = lambda *args: None
        window.import_paths([first.path, second.path])
        second_id = window.session.sources[1].instance_id
        window.table.selectRow(1)
        APP.processEvents()
        self.assertEqual(window.selected_source, second_id)
        self.assertEqual(window.plate_selector.currentText(), "Plate_02")
        order = [s.instance_id for s in window.session.sources]
        window.session.reorder(order[::-1])
        window.after_reorder()
        self.assertEqual(window.selected_source, second_id)
        self.assertEqual(window.plate_selector.currentText(), "Plate_01")
        window.import_paths([second.path])
        self.assertEqual(window.selected_source, second_id)
        self.assertTrue(window.highlighted_wells)
        window.remove_selected()
        self.assertIsNone(window.selected_source)
        self.assertIsNone(window.plate.hovered_well)

    def test_corrupt_assignment_data_fails_closed(self):
        src = source(self.root, ["A"], "bad.fa")
        plan = build_plan([src])
        view = PlateViewer()
        self.addCleanup(view.close)
        mutations = [
            replace(plan.assignments[0], side="P3"),
            replace(plan.assignments[0], target="WRONG"),
            replace(plan.assignments[0], well=plan.assignments[1].well),
        ]
        for mutation in mutations:
            broken = replace(plan, assignments=(mutation,) + plan.assignments[1:])
            with self.subTest(mutation=mutation), self.assertRaises(ContractError):
                view.set_layout(broken, "Plate_01")
        with self.assertRaises(ContractError):
            view.set_layout(replace(plan, assignments=plan.assignments[:-1]), "Plate_01")
        unknown = replace(plan.assignments[0], source_id="missing-source")
        with self.assertRaises(ContractError):
            view.set_layout(replace(plan, assignments=(unknown,) + plan.assignments[1:]), "Plate_01")
        view.set_layout(plan, "Plate_01", "stale-source-selection")
        self.assertEqual(len(view._assignments), 2)
        view.set_layout(build_plan([]), "", "stale-source-selection")
        self.assertEqual(view._assignments, {})

    def test_hover_clears_on_plate_navigation_and_source_removal(self):
        window = MainWindow(history_path=self.root / 'history-navigation.sqlite3')
        window.show()
        window.timer.stop()
        self.addCleanup(window.close)
        src = source(self.root, ["A"] * 49, "multi.fa")
        window.import_paths([src.path])
        window.table.selectRow(0)
        window.plate._set_hover("A1")
        self.assertEqual(window.plate.hovered_well, "A1")
        window.next_plate()
        self.assertEqual(window.plate_selector.currentText(), "Plate_02")
        self.assertIsNone(window.plate.hovered_well)
        window.plate._set_hover("A1")
        window.remove_selected()
        self.assertIsNone(window.plate.hovered_well)
        self.assertEqual(window.plate._assignments, {})

    def test_eight_modes_multiplate_long_content_and_hover_does_not_recompute(self):
        long_target = "長い標的_" + "T" * 240
        src = source(self.root, [long_target] * 49, "long.fa")
        for orientation, allocation, spanning in itertools.product(
                ["Horizontal", "Vertical"], ["Target-separated", "Continuous"], ["Allow", "Disallow"]):
            policy = PlacementPolicy(orientation, allocation, spanning)
            if spanning == "Disallow":
                with self.assertRaises(ContractError):
                    build_plan([src], policy)
                continue
            plan = build_plan([src], policy)
            view = self.viewer(plan)
            self.assertEqual(len(view._assignments), 96)
            view.set_layout(plan, "Plate_02", src.instance_id)
            self.assertEqual(len(view._assignments), 2)
            self.assertTrue(view.segments)
        window = MainWindow(history_path=self.root / 'history-long.sqlite3')
        window.show()
        window.timer.stop()
        self.addCleanup(window.close)
        long_sequence = "ACGT" * 500
        path = self.root / "long-sequence.fa"
        path.write_text(f">Long|candidate=C|P1\n{long_sequence}\n>Long|candidate=C|P2\n{long_sequence}\n")
        window.import_paths([str(path)])
        original_recompute = window.session.recompute
        calls = []
        window.session.recompute = lambda: calls.append(True)
        window.plate._set_hover("A1")
        APP.processEvents()
        self.assertEqual(calls, [])
        self.assertIn(long_sequence, window.details.toPlainText())
        self.assertIn("Sequence length: 2000", window.details.toPlainText())
        window.session.recompute = original_recompute


if __name__ == "__main__":
    unittest.main()
