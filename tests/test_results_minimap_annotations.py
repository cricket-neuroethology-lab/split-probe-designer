from __future__ import annotations

import os
import unittest
from importlib.util import find_spec

from split_probe_designer.ui.widgets.results_minimap_contract import (
    ANNOTATION_COLOR_HEX,
    MINIMAP_RENDER_LAYER_ORDER,
    annotation_color_hex,
    annotation_label_rect,
    annotation_label_fits,
    minimap_scale_length,
)


os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


class ResultsMinimapAnnotationTests(unittest.TestCase):
    def test_long_target_scale_prefers_selected_target_length(self) -> None:
        self.assertEqual(
            minimap_scale_length(selected_target_length=1251, max_tile_end=239),
            1251,
        )

    def test_scale_fallback_is_only_used_without_selected_target_length(self) -> None:
        self.assertEqual(
            minimap_scale_length(selected_target_length=0, max_tile_end=239),
            239,
        )
        self.assertEqual(
            minimap_scale_length(selected_target_length=0, max_tile_end=0),
            1,
        )

    def test_annotation_color_mapping_contract(self) -> None:
        self.assertEqual(set(ANNOTATION_COLOR_HEX), {"ORF", "UTR5", "UTR3", "exon", "custom"})
        self.assertEqual(annotation_color_hex("ORF"), ("#D7E9FA", "#1E5A8A"))
        self.assertEqual(annotation_color_hex("UTR5"), ("#FDE3C5", "#A65300"))
        self.assertEqual(annotation_color_hex("UTR3"), ("#DDF2D8", "#2F6B2F"))
        self.assertEqual(annotation_color_hex("exon"), ("#E9DDF6", "#5A3B8A"))
        self.assertEqual(annotation_color_hex("custom"), ("#E5E5E5", "#555555"))
        self.assertEqual(annotation_color_hex("unknown"), annotation_color_hex("custom"))

    def test_label_width_gating_contract(self) -> None:
        self.assertTrue(annotation_label_fits(label_width=20, interval_width=24))
        self.assertFalse(annotation_label_fits(label_width=21, interval_width=24))

    def test_annotation_label_rect_is_centered_above_bar(self) -> None:
        x, y, width, height = annotation_label_rect(
            interval_x0=100.0,
            interval_x1=180.0,
            bar_y=40.0,
            label_width=30,
            label_height=10,
            vertical_gap=2,
        )
        self.assertEqual((x, y, width, height), (125.0, 28.0, 30.0, 10.0))

    def test_render_layer_order_contract(self) -> None:
        self.assertEqual(
            MINIMAP_RENDER_LAYER_ORDER,
            (
                "background",
                "target_bar_fill",
                "annotation_fill",
                "target_bar_border",
                "pair_tile",
                "annotation_label",
                "selected_candidate_foreground",
            ),
        )

    def test_set_rows_accepts_annotation_rows(self) -> None:
        if find_spec("PyQt6") is None:
            self.skipTest("PyQt6 is not installed in this Python environment")

        from PyQt6.QtWidgets import QApplication

        from split_probe_designer.ui.widgets.results_minimap_widget import ResultsMinimapWidget

        app = QApplication.instance() or QApplication([])
        widget = ResultsMinimapWidget()
        initial_minimum_height = widget.minimumHeight()

        widget.set_rows(
            [
                {
                    "candidate_id": "C001",
                    "target_id": "T001",
                    "tile_start_1based": 10,
                    "tile_end_1based": 20,
                }
            ],
            selected_candidate_id="C001",
            selected_target_id="T001",
            selected_target_length=100,
            annotations=[
                {
                    "annotation_type": "ORF",
                    "start_1based": 1,
                    "end_1based": 50,
                    "label": "orf",
                    "sort_order": 1,
                }
            ],
        )

        self.assertEqual(widget.minimumHeight(), initial_minimum_height)
        self.assertEqual(len(widget._annotations), 1)
        app.processEvents()


if __name__ == "__main__":
    unittest.main()
