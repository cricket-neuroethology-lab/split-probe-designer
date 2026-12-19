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


def _asset_row(asset_id: str, kind: str) -> dict[str, object]:
    return {
        "asset_id": asset_id,
        "display_name": asset_id,
        "asset_kind": kind,
        "normalized_sequence": "ACGTACGTAC",
        "spacer_seq": "",
        "is_enabled": 1,
        "validation_status": "ok",
    }


class AssetsTabAuditResultsQtTests(unittest.TestCase):
    def _make_tab(self):
        from split_probe_designer.ui.tabs.assets_tab import AssetsTab

        tab = AssetsTab()
        self.addCleanup(tab.close)
        return tab

    def test_sequence_asset_audit_results_show_structured_fields(self) -> None:
        self._app = _qt_app()
        from PyQt6.QtCore import Qt

        tab = self._make_tab()
        tab._sequence_assets = [_asset_row("P1S41", "adaptor_5p")]
        tab._audit_rows = [
            {
                "asset_id": "P1S41",
                "genome_id": "genome_1",
                "asset_display_name": "P1S41",
                "asset_kind": "adaptor_5p",
                "audit_status": "completed",
                "off_target_detected": 1,
                "exact_hit_count": 10,
                "near_hit_count": 11,
                "total_hit_count": 21,
                "summary_json": {
                    "hits": [
                        {"sseqid": "contig_1", "pident": 100.0, "qcovhsp": 100.0, "sstart": 5, "send": 25, "mismatch": 0},
                        {"sseqid": "contig_2", "pident": 92.5, "qcovhsp": 88.0, "sstart": 100, "send": 120, "mismatch": 2},
                    ]
                },
            }
        ]
        tab.asset_audit_genome_combo.addItem("Gbim_ASM5650659v1 (genome_1)", "genome_1")
        tab._populate_sequence_asset_controls()

        self.assertEqual(tab.asset_audit_genome_value.text(), "Gbim_ASM5650659v1 (genome_1)")
        self.assertEqual(tab.asset_audit_status_value.text(), "FAIL")
        self.assertEqual(tab.asset_audit_asset_value.text(), "P1S41")
        self.assertEqual(tab.asset_audit_role_value.text(), "5' adaptor")
        self.assertEqual(tab.asset_audit_hits_value.text(), "21")
        self.assertEqual(tab.asset_audit_hits_table.rowCount(), 2)
        self.assertEqual(tab.asset_audit_hits_table.item(0, 0).text(), "contig_1")
        stored_hit = tab.asset_audit_hits_table.item(0, 0).data(Qt.ItemDataRole.UserRole)
        self.assertEqual(stored_hit.get("sseqid"), "contig_1")

    def test_pair_audit_results_do_not_mix_up_5p_and_3p(self) -> None:
        self._app = _qt_app()
        tab = self._make_tab()
        tab._sequence_assets = [
            _asset_row("P1A161", "adaptor_5p"),
            _asset_row("P2A161", "adaptor_3p"),
        ]
        tab._audit_rows = [
            {
                "asset_id": "P1A161",
                "genome_id": "genome_1",
                "asset_display_name": "P1A161",
                "asset_kind": "adaptor_5p",
                "total_hit_count": 21,
                "summary_json": {
                    "hits": [{"sseqid": "c5", "pident": 100.0, "qcovhsp": 100.0, "sstart": 1, "send": 20, "mismatch": 0}]
                },
            },
            {
                "asset_id": "P2A161",
                "genome_id": "genome_1",
                "asset_display_name": "P2A161",
                "asset_kind": "adaptor_3p",
                "total_hit_count": 14,
                "summary_json": {
                    "hits": [{"sseqid": "c3", "pident": 95.0, "qcovhsp": 90.0, "sstart": 1, "send": 15, "mismatch": 1}]
                },
            },
        ]
        tab._pair_rows = [
            {
                "pair_id": "PAIR1",
                "pair_name": "Pair 1",
                "adaptor_5p_asset_id": "P1A161",
                "adaptor_3p_asset_id": "P2A161",
                "is_enabled": 1,
            }
        ]
        tab.pair_audit_genome_combo.addItem("Gbim_ASM5650659v1 (genome_1)", "genome_1")
        tab._populate_sequence_asset_controls()
        tab._populate_pair_controls()

        self.assertEqual(tab.pair_audit_status_value.text(), "FAIL")
        self.assertEqual(tab.pair_audit_left_asset_value.text(), "P1A161")
        self.assertEqual(tab.pair_audit_right_asset_value.text(), "P2A161")
        self.assertEqual(tab.pair_audit_left_status_value.text(), "FAIL")
        self.assertEqual(tab.pair_audit_right_status_value.text(), "FAIL")
        self.assertEqual(tab.pair_audit_left_hits_value.text(), "21")
        self.assertEqual(tab.pair_audit_right_hits_value.text(), "14")

        rows = tab.pair_audit_hits_table.rowCount()
        self.assertEqual(rows, 2)
        by_side = {
            tab.pair_audit_hits_table.item(r, 0).text(): tab.pair_audit_hits_table.item(r, 1).text()
            for r in range(rows)
        }
        self.assertEqual(by_side, {"5'": "c5", "3'": "c3"})

    def test_no_hits_case_shows_safe_placeholder_row(self) -> None:
        self._app = _qt_app()
        tab = self._make_tab()
        tab._sequence_assets = [_asset_row("A1", "adaptor_5p")]
        tab._audit_rows = [
            {
                "asset_id": "A1",
                "genome_id": "genome_1",
                "asset_display_name": "A1",
                "asset_kind": "adaptor_5p",
                "total_hit_count": 0,
                "summary_json": {"hits": []},
            }
        ]
        tab.asset_audit_genome_combo.addItem("Genome (genome_1)", "genome_1")
        tab._populate_sequence_asset_controls()

        self.assertEqual(tab.asset_audit_status_value.text(), "PASS")
        self.assertEqual(tab.asset_audit_hits_value.text(), "0")
        self.assertEqual(tab.asset_audit_hits_table.rowCount(), 1)
        self.assertEqual(tab.asset_audit_hits_table.item(0, 0).text(), "No hits")

    def test_missing_legacy_audit_data_does_not_crash(self) -> None:
        self._app = _qt_app()
        tab = self._make_tab()
        tab._sequence_assets = [_asset_row("LEGACY1", "adaptor_5p")]
        tab._audit_rows = []  # never audited -- legacy asset with no cached result
        tab.asset_audit_genome_combo.addItem("Genome (genome_1)", "genome_1")

        tab._populate_sequence_asset_controls()

        self.assertEqual(tab.asset_audit_status_value.text(), "NOT AUDITED")
        self.assertEqual(tab.asset_audit_hits_value.text(), "-")
        self.assertEqual(tab.asset_audit_hits_table.rowCount(), 1)
        self.assertEqual(tab.asset_audit_hits_table.item(0, 0).text(), "No hits")

    def test_no_genome_selected_does_not_crash_and_shows_defaults(self) -> None:
        self._app = _qt_app()
        tab = self._make_tab()
        tab._sequence_assets = [_asset_row("A1", "adaptor_5p")]
        tab._audit_rows = []
        tab._populate_sequence_asset_controls()

        self.assertEqual(tab.asset_audit_genome_value.text(), "-")
        self.assertEqual(tab.asset_audit_status_value.text(), "NOT AUDITED")
        self.assertEqual(tab.asset_audit_hits_table.rowCount(), 1)

    def test_existing_pair_audit_backend_status_rule_is_unchanged(self) -> None:
        self._app = _qt_app()
        tab = self._make_tab()
        tab._audit_rows = [
            {"asset_id": "A", "genome_id": "g1", "total_hit_count": 0},
            {"asset_id": "B", "genome_id": "g1", "total_hit_count": 0},
        ]
        pair_row = {"adaptor_5p_asset_id": "A", "adaptor_3p_asset_id": "B"}
        summary = tab._pair_audit_summary(pair_row, "g1")
        self.assertEqual(summary["pair_status"], "pass")

        tab._audit_rows[0]["total_hit_count"] = 3
        summary = tab._pair_audit_summary(pair_row, "g1")
        self.assertEqual(summary["pair_status"], "fail")


if __name__ == "__main__":
    unittest.main()
