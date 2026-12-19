from __future__ import annotations

import os
import unittest
from importlib.util import find_spec


def _qt_app():
    if find_spec("PyQt6") is None:
        raise unittest.SkipTest("PyQt6 is not available")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PyQt6.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


def _sample_row() -> dict[str, object]:
    return {
        "candidate_id": "C1",
        "final_rank_display": "1",
        "target_display": "GbSerT",
        "tile_start_1based": 10,
        "tile_end_1based": 30,
        "p1_display_full": "AAACCC",
        "p2_display_full": "GGGTTT",
    }


def _base_settings(**overrides: object) -> dict[str, object]:
    settings = {
        "scope": "all",
        "include_rank": True,
        "include_candidate_id": True,
        "include_target": True,
        "include_tile": True,
        "include_penalty": False,
        "include_adapter": False,
    }
    settings.update(overrides)
    return settings


class FastaExportAdapterOptionTests(unittest.TestCase):
    def _make_tab(self):
        from split_probe_designer.ui.tabs.results_tab import ResultsTab

        tab = ResultsTab()
        self.addCleanup(tab.close)
        return tab

    def test_option_off_is_backward_compatible_with_existing_header_format(self) -> None:
        self._app = _qt_app()
        tab = self._make_tab()
        tab._run_context = {"selected_adaptor_pair_name": "R-S73"}

        header = tab._build_export_header(_sample_row(), _base_settings(include_adapter=False), "P1")

        self.assertNotIn("adapter=", header)
        self.assertEqual(header, ">GbSerT|rank=1|candidate=C1|tile=10-30|P1")

    def test_option_on_adds_adapter_metadata_and_leaves_sequence_body_unchanged(self) -> None:
        self._app = _qt_app()
        tab = self._make_tab()
        tab._run_context = {"selected_adaptor_pair_name": "R-S73"}

        fasta_text = tab._build_fasta_export_text([_sample_row()], _base_settings(include_adapter=True))
        lines = fasta_text.splitlines()

        self.assertEqual(lines[0], ">GbSerT|rank=1|candidate=C1|tile=10-30|adapter=R-S73|P1")
        self.assertEqual(lines[1], "AAACCC")
        self.assertEqual(lines[2], ">GbSerT|rank=1|candidate=C1|tile=10-30|adapter=R-S73|P2")
        self.assertEqual(lines[3], "GGGTTT")

    def test_adapter_fallback_order_prefers_name_then_pair_id_then_library_id_then_unknown(self) -> None:
        self._app = _qt_app()
        tab = self._make_tab()

        tab._run_context = {"selected_adaptor_pair_id": "PAIR7", "adapter_library_id": "LIB1"}
        self.assertEqual(tab._resolve_adapter_display_value({}), "PAIR7")

        tab._run_context = {"adapter_library_id": "LIB1"}
        self.assertEqual(tab._resolve_adapter_display_value({}), "LIB1")

        tab._run_context = {}
        self.assertEqual(tab._resolve_adapter_display_value({}), "Unknown")

        tab._run_context = {"selected_adaptor_pair_name": "RUN-LEVEL"}
        row_with_override = {"selected_adaptor_pair_name": "ROW-LEVEL"}
        self.assertEqual(tab._resolve_adapter_display_value(row_with_override), "ROW-LEVEL")

    def test_export_dialog_preview_matches_actual_export_header(self) -> None:
        self._app = _qt_app()
        from split_probe_designer.ui.dialogs.export_dialog import ExportDialog

        tab = self._make_tab()
        tab._run_context = {"selected_adaptor_pair_name": "R-S73"}
        row = _sample_row()

        dialog = ExportDialog(
            None,
            sample_record=row,
            displayed_count=1,
            checked_count=0,
            adapter_display=tab._resolve_adapter_display_value(row),
        )
        self.addCleanup(dialog.close)
        dialog._include_adapter_checkbox.setChecked(True)

        preview_header = dialog._build_fasta_header("P1")
        actual_header = tab._build_export_header(row, _base_settings(include_adapter=True), "P1")
        self.assertEqual(preview_header, actual_header)

        settings = dialog.export_settings()
        self.assertTrue(settings["include_adapter"])


if __name__ == "__main__":
    unittest.main()
