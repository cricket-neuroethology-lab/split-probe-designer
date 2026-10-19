from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PyQt5.QtWidgets import QApplication, QHeaderView

from split_probe_designer.db.asset_db import (
    get_external_tool_profile,
    initialize_asset_db,
    set_environment_config,
)
from split_probe_designer.ui import external_tools_widget as module


class MemorySettings:
    values: dict[str, object] = {}

    def value(self, key: str, default=None):
        return self.values.get(key, default)

    def setValue(self, key: str, value) -> None:
        self.values[key] = value

    def sync(self) -> None:
        return None


class CondaToolTableColumnTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.db = Path(self.temp.name) / "assets.sqlite3"
        initialize_asset_db(self.db)
        set_environment_config(
            self.db,
            resolution_mode="conda_env",
            conda_executable_path="/saved/conda",
            conda_env_name="saved-env",
            env_python_path="",
            auto_detect_on_startup=0,
        )
        MemorySettings.values.clear()
        self.settings_patch = patch.object(module, "QSettings", MemorySettings)
        self.path_patch = patch.object(
            module.ExternalToolsWidget, "_resolve_asset_db_path", return_value=self.db
        )
        self.settings_patch.start()
        self.path_patch.start()
        self.addCleanup(self.settings_patch.stop)
        self.addCleanup(self.path_patch.stop)
        self.widget = self._new_widget()

    def _new_widget(self):
        widget = module.ExternalToolsWidget()
        widget.resize(1200, 900)
        widget.show()
        self.app.processEvents()
        self.addCleanup(lambda: self._close(widget))
        return widget

    def _close(self, widget):
        widget.shutdown_workers()
        widget.close()
        self.app.processEvents()

    def _widths(self, widget=None):
        table = (widget or self.widget).conda_results_table
        return [table.columnWidth(index) for index in range(4)]

    def test_all_columns_are_interactive_with_readable_defaults(self):
        table = self.widget.conda_results_table
        header = table.horizontalHeader()
        for column in range(4):
            self.assertEqual(header.sectionResizeMode(column), QHeaderView.Interactive)
        detected_width = table.fontMetrics().horizontalAdvance("Detected") + 24
        self.assertGreaterEqual(table.columnWidth(2), detected_width)
        self.assertGreaterEqual(
            table.columnWidth(3), module.CONDA_TOOL_TABLE_MIN_PATH_WIDTH
        )
        self.assertGreater(table.columnWidth(3), table.columnWidth(0))
        self.assertEqual(table.selectionMode(), table.NoSelection)
        self.assertEqual(table.editTriggers(), table.NoEditTriggers)

    def test_manual_widths_persist_outside_scientific_profile_and_restore(self):
        header = self.widget.conda_results_table.horizontalHeader()
        expected = [211, 137, 193, 509]
        for column, width in enumerate(expected):
            header.resizeSection(column, width)
        self.app.processEvents()

        raw = MemorySettings.values[module.CONDA_TOOL_TABLE_WIDTHS_KEY]
        self.assertEqual(json.loads(str(raw)), expected)
        self.assertIsNone(get_external_tool_profile(self.db))

        restored = self._new_widget()
        self.assertEqual(self._widths(restored), expected)
        self.assertIsNone(get_external_tool_profile(self.db))

    def test_window_resize_does_not_reset_user_widths(self):
        header = self.widget.conda_results_table.horizontalHeader()
        expected = [205, 145, 190, 470]
        for column, width in enumerate(expected):
            header.resizeSection(column, width)
        self.app.processEvents()
        self.widget.resize(1700, 1050)
        self.app.processEvents()
        self.assertEqual(self._widths(), expected)

    def test_invalid_saved_widths_fall_back_to_readable_defaults(self):
        self._close(self.widget)
        MemorySettings.values[module.CONDA_TOOL_TABLE_WIDTHS_KEY] = "[1, 2, 3]"
        fallback = self._new_widget()
        widths = self._widths(fallback)
        self.assertEqual(len(widths), 4)
        self.assertTrue(all(width >= 48 for width in widths))
        self.assertGreaterEqual(widths[3], module.CONDA_TOOL_TABLE_MIN_PATH_WIDTH)


if __name__ == "__main__":
    unittest.main()
