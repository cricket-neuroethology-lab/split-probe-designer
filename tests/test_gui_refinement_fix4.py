from __future__ import annotations

import inspect
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt5.QtCore import QPoint
from PyQt5.QtWidgets import QApplication, QGridLayout

from split_probe_designer.db.asset_db import initialize_asset_db
from split_probe_designer.ui import external_tools_widget as external_tools
from split_probe_designer.ui.tabs.run_setup_tab import RunSetupTab
from split_probe_designer.ui.widgets.run_config_selector_panel import (
    RunConfigSelectorPanel,
)


class GuiRefinementFix4Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def _run_setup_tab(self) -> RunSetupTab:
        with (
            patch.object(RunConfigSelectorPanel, "refresh_from_asset_db", return_value=None),
            patch.object(RunSetupTab, "_reload_adaptor_pair_selector", return_value=None),
            patch.object(RunSetupTab, "refresh_validation_summary", return_value=None),
            patch.object(RunSetupTab, "_poll_run_status", return_value=None),
        ):
            tab = RunSetupTab()
        self.addCleanup(tab.close)
        return tab

    def _external_widget(self) -> external_tools.ExternalToolsWidget:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        db = Path(temporary.name) / "assets.sqlite3"
        initialize_asset_db(db)
        with patch.object(external_tools.ExternalToolsWidget, "_resolve_asset_db_path", return_value=db):
            widget = external_tools.ExternalToolsWidget()
        self.addCleanup(widget.close)
        widget.resolution_mode_combo.setCurrentIndex(
            widget.resolution_mode_combo.findData("external_path")
        )
        return widget

    @staticmethod
    def _x(widget, root) -> int:
        return widget.mapTo(root, QPoint()).x()

    def test_owner_directed_historical_tab1_geometry_replaces_fix4_equal_width(self) -> None:
        tab = self._run_setup_tab()
        tab.show()
        for width in (960, 1280, 1600):
            tab.resize(width, 900)
            self.app.processEvents()
            self.assertGreater(tab.validation_group.width(), tab.run_config_panel.width())
        lower_layout = tab.main_splitter.widget(1).layout()
        self.assertEqual(lower_layout.stretch(0), 1)
        self.assertEqual(lower_layout.stretch(1), 2)
        self.assertEqual(tab.run_config_panel.adaptor_pair_combo.maximumWidth(), 16777215)
        self.assertEqual(tab.run_config_panel.annotation_button.maximumWidth(), 16777215)

    def test_executable_sections_share_one_five_column_grid(self) -> None:
        widget = self._external_widget()
        layout = widget._shared_executable_grid
        self.assertIsInstance(layout, QGridLayout)
        self.assertIs(widget._explicit_tools_layout, layout)
        self.assertIs(widget._rna_tools_layout, layout)
        generic = external_tools.TOOL_NAMES[0]
        for section_widgets in (
            (
                widget._tool_version_labels[generic],
                widget._tool_status_labels[generic],
                widget._tool_path_edits[generic],
                widget._tool_browse_buttons[generic],
            ),
            (
                widget._rna_version_labels["rnastructure"]["Fold"],
                widget._rna_status_labels["rnastructure"]["Fold"],
                widget._rna_path_edits["rnastructure"]["Fold"],
                widget._rna_browse_buttons["rnastructure"]["Fold"],
            ),
        ):
            columns = []
            for child in section_widgets:
                index = layout.indexOf(child)
                self.assertGreaterEqual(index, 0)
                _row, column, _row_span, _column_span = layout.getItemPosition(index)
                columns.append(column)
            self.assertEqual(columns, [1, 2, 3, 4])

    def test_column_alignment_status_gap_and_resize(self) -> None:
        widget = self._external_widget()
        widget.show()
        generic = external_tools.TOOL_NAMES[0]
        external_status = widget._tool_status_labels[generic]
        rna_status = widget._rna_status_labels["rnastructure"]["Fold"]
        external_status.setText("Not configured")
        rna_status.setText("Not configured")
        for width in (960, 1280, 1600):
            widget.resize(width, 1200)
            self.app.processEvents()
            external_widgets = (
                widget._tool_version_labels[generic],
                external_status,
                widget._tool_path_edits[generic],
                widget._tool_browse_buttons[generic],
            )
            rna_widgets = (
                widget._rna_version_labels["rnastructure"]["Fold"],
                rna_status,
                widget._rna_path_edits["rnastructure"]["Fold"],
                widget._rna_browse_buttons["rnastructure"]["Fold"],
            )
            external_positions = [self._x(child, widget) for child in external_widgets]
            rna_positions = [self._x(child, widget) for child in rna_widgets]
            self.assertLessEqual(abs(external_positions[0] - rna_positions[0]), 1)
            self.assertLessEqual(abs(external_positions[1] - rna_positions[1]), 1)
            self.assertLessEqual(abs(external_positions[2] - rna_positions[2]), 1)
            external_browse_right = external_positions[3] + external_widgets[3].width()
            rna_browse_right = rna_positions[3] + rna_widgets[3].width()
            self.assertLessEqual(abs(external_browse_right - rna_browse_right), 1)
            external_gap = external_positions[2] - (
                external_positions[1] + external_status.width()
            )
            rna_gap = rna_positions[2] - (rna_positions[1] + rna_status.width())
            self.assertGreaterEqual(external_gap, 24)
            self.assertGreaterEqual(rna_gap, 24)
            self.assertGreater(external_widgets[2].width(), 0)
            self.assertLessEqual(external_browse_right, widget.width())
            self.assertLessEqual(rna_browse_right, widget.width())

    def test_larger_font_preserves_shared_geometry(self) -> None:
        widget = self._external_widget()
        font = widget.font()
        font.setPointSize(font.pointSize() + 2)
        widget.setFont(font)
        widget.resize(1280, 1200)
        widget.show()
        self.app.processEvents()
        generic = external_tools.TOOL_NAMES[0]
        pairs = (
            (widget._tool_version_labels[generic], widget._rna_version_labels["rnastructure"]["Fold"]),
            (widget._tool_status_labels[generic], widget._rna_status_labels["rnastructure"]["Fold"]),
            (widget._tool_path_edits[generic], widget._rna_path_edits["rnastructure"]["Fold"]),
        )
        for external, rna in pairs:
            self.assertLessEqual(abs(self._x(external, widget) - self._x(rna, widget)), 1)

    def test_mode_switch_keeps_headers_and_labels_with_their_rows(self) -> None:
        widget = self._external_widget()
        widget.show()
        self.app.processEvents()
        generic = external_tools.TOOL_NAMES[0]
        self.assertTrue(widget._external_tool_headers[0].isVisible())
        self.assertTrue(widget._tool_name_labels[generic].isVisible())
        self.assertFalse(widget._rna_conda_env_labels["rnastructure"].isVisible())
        self.assertFalse(widget._rna_conda_env_edits["rnastructure"].isVisible())
        self.assertTrue(widget._rna_executable_dir_labels["rnastructure"].isVisible())

        widget.resolution_mode_combo.setCurrentIndex(
            widget.resolution_mode_combo.findData("conda_env")
        )
        self.app.processEvents()
        self.assertFalse(widget._external_tool_headers[0].isVisible())
        self.assertFalse(widget._tool_name_labels[generic].isVisible())

        widget.resolution_mode_combo.setCurrentIndex(
            widget.resolution_mode_combo.findData("external_path")
        )
        self.app.processEvents()
        self.assertTrue(widget._external_tool_headers[0].isVisible())
        self.assertTrue(widget._tool_name_labels[generic].isVisible())

    def test_no_timer_or_manual_geometry_synchronization(self) -> None:
        source = Path(inspect.getsourcefile(external_tools) or "").read_text()
        for forbidden in (
            "QTimer",
            "singleShot",
            "def resizeEvent",
            "setGeometry(",
            "_synchronize_external_grid",
        ):
            self.assertNotIn(forbidden, source)


if __name__ == "__main__":
    unittest.main()
