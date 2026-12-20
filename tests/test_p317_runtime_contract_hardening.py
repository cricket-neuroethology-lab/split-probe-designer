from __future__ import annotations

import os
import unittest
from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory


def _qt_app():
    if find_spec("PyQt6") is None:
        raise unittest.SkipTest("PyQt6 is not available")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PyQt6.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


# ---------------------------------------------------------------------------
# P317-1: ResultsTab.set_history_context()'s history_db_path must survive
# refresh_results(); only fall back to the auto-resolved default when no
# explicit path was supplied.
# ---------------------------------------------------------------------------
class ExplicitHistoryDbPathTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._app = _qt_app()

    def test_explicit_history_path_remains_active_after_refresh(self) -> None:
        from split_probe_designer.ui.tabs.results_tab import ResultsTab

        tab = ResultsTab()
        self.addCleanup(tab.close)

        with TemporaryDirectory() as tmp_dir:
            explicit_path = str(Path(tmp_dir) / "history.sqlite3")
            tab.set_history_context(history_db_path=explicit_path, run_id="RUN_X")
            self.assertEqual(tab._history_db_path, explicit_path)
            self.assertEqual(tab._history_db_path_edit.text(), explicit_path)

            # A subsequent refresh (e.g. a manual "Refresh" action, or any
            # internal call to refresh_results()) must not silently fall back
            # to the auto-resolved default -- this was the P316 finding.
            tab.refresh_results()
            self.assertEqual(tab._history_db_path, explicit_path)
            self.assertEqual(tab._history_db_path_edit.text(), explicit_path)

    def test_default_path_used_when_no_explicit_path_supplied(self) -> None:
        from split_probe_designer.ui.tabs.results_tab import ResultsTab

        tab = ResultsTab()
        self.addCleanup(tab.close)

        # A fresh tab (constructor already ran _apply_auto_context()) that
        # never had set_history_context() called must keep resolving the
        # auto default on every refresh, exactly as before P317 -- this is
        # the real, only currently-exercised code path (on_tab_activated,
        # the Saved Runs dialog).
        expected_default = tab._default_history_db_path()
        tab.refresh_results()
        self.assertEqual(tab._history_db_path, expected_default)
        self.assertEqual(tab._history_db_path_edit.text(), expected_default)

    def test_set_history_context_with_empty_path_falls_back_to_default(self) -> None:
        from split_probe_designer.ui.tabs.results_tab import ResultsTab

        tab = ResultsTab()
        self.addCleanup(tab.close)

        expected_default = tab._default_history_db_path()
        tab.set_history_context(history_db_path="", run_id="RUN_X")
        self.assertEqual(tab._history_db_path, expected_default)

    def test_apply_auto_history_db_path_clears_explicit_override(self) -> None:
        from split_probe_designer.ui.tabs.results_tab import ResultsTab

        tab = ResultsTab()
        self.addCleanup(tab.close)

        with TemporaryDirectory() as tmp_dir:
            explicit_path = str(Path(tmp_dir) / "history.sqlite3")
            tab.set_history_context(history_db_path=explicit_path, run_id="RUN_X")
            self.assertEqual(tab._history_db_path, explicit_path)

            # The Saved Runs / Restore Targets flows call
            # _apply_auto_history_db_path() directly wanting the default
            # regardless of any prior explicit context.
            tab._apply_auto_history_db_path()
            tab.refresh_results()
            self.assertEqual(tab._history_db_path, tab._default_history_db_path())


# ---------------------------------------------------------------------------
# P317-2: a requested-but-unrunnable Structure QC (history_db_path missing)
# must be recorded as an explicit runtime/configuration failure, not left
# indistinguishable from "not requested".
# ---------------------------------------------------------------------------
class StructureStatusReasonPersistenceTests(unittest.TestCase):
    def _make_run_db(self, tmp_dir: str):
        from split_probe_designer.jobs.design_run_stub import _initialize_run_db

        return _initialize_run_db(Path(tmp_dir) / "run_db.sqlite3")

    def _insert_base_row(self, conn, candidate_id: str = "C1") -> None:
        from split_probe_designer.jobs.design_run_stub import _insert_candidate_score_rows

        _insert_candidate_score_rows(
            conn,
            [
                {
                    "candidate_id": candidate_id,
                    "target_id": "T1",
                    "eligible_for_ranking": 1,
                    "selection_score": 55.1234,
                    "structure_status": "not_requested",
                    "tm_component_score": 0.5,
                    "primer3_component_score": 0.5,
                    "repeat_component_score": 0.5,
                    "score_contract_version": "weighted_score_v1",
                }
            ],
            standalone=True,
        )
        conn.commit()

    def test_engine_failed_with_history_db_unavailable_reason_persists(self) -> None:
        from split_probe_designer.jobs.design_run_stub import _update_candidate_score_structure_result

        with TemporaryDirectory() as tmp_dir:
            conn = self._make_run_db(tmp_dir)
            self._insert_base_row(conn)

            _update_candidate_score_structure_result(
                conn,
                candidate_id="C1",
                structure_status="engine_failed",
                structure_status_reason="history_db_unavailable",
            )
            conn.commit()

            row = conn.execute(
                "SELECT structure_status, structure_status_reason, structure_component_score, "
                "structure_adjusted_score, selection_score FROM candidate_score WHERE candidate_id='C1'"
            ).fetchone()
            self.assertEqual(row[0], "engine_failed")
            self.assertEqual(row[1], "history_db_unavailable")
            # Not a candidate biological failure: no fabricated score values.
            self.assertIsNone(row[2])
            self.assertIsNone(row[3])
            # selection_score (source of truth for subset/rank) is untouched.
            self.assertEqual(row[4], 55.1234)

    def test_normal_completed_path_reason_stays_none(self) -> None:
        """Sanity: the pre-existing success path (no reason argument) must
        not regress -- structure_status_reason stays NULL when omitted."""
        from split_probe_designer.jobs.design_run_stub import _update_candidate_score_structure_result

        with TemporaryDirectory() as tmp_dir:
            conn = self._make_run_db(tmp_dir)
            self._insert_base_row(conn)

            _update_candidate_score_structure_result(
                conn,
                candidate_id="C1",
                structure_status="completed",
                structure_component_score=0.8,
                structure_adjusted_score=70.0,
                component_weights_json='{"tm": 1.0, "primer3": 1.0, "repeat": 1.0, "structure": 1.0}',
            )
            conn.commit()

            row = conn.execute(
                "SELECT structure_status, structure_status_reason, structure_component_score, "
                "structure_adjusted_score FROM candidate_score WHERE candidate_id='C1'"
            ).fetchone()
            self.assertEqual(row[0], "completed")
            self.assertIsNone(row[1])
            self.assertEqual(row[2], 0.8)
            self.assertEqual(row[3], 70.0)

    def test_engine_none_default_insert_stays_not_requested_with_no_reason(self) -> None:
        """engine=='none': candidate_score rows keep their insert-time
        default (not_requested, reason=NULL) -- neither branch in main()
        ever touches them, since _resolve_requested_full_probe_qc_engines
        returns an empty executed-engines list for 'none'."""
        with TemporaryDirectory() as tmp_dir:
            conn = self._make_run_db(tmp_dir)
            self._insert_base_row(conn)

            row = conn.execute(
                "SELECT structure_status, structure_status_reason FROM candidate_score WHERE candidate_id='C1'"
            ).fetchone()
            self.assertEqual(row[0], "not_requested")
            self.assertIsNone(row[1])


if __name__ == "__main__":
    unittest.main()
