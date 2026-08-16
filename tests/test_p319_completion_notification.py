from __future__ import annotations

import os
import unittest
from dataclasses import dataclass
from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import MagicMock, patch


def _qt_app():
    if find_spec("PyQt5") is None:
        raise unittest.SkipTest("PyQt5 is not available")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PyQt5.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


@dataclass
class _Target:
    target_id: str
    target_name: str
    sequence: str
    length: int
    canonical_count: int
    ambiguous_count: int
    invalid_count: int
    status: str


def _selector_state() -> dict[str, object]:
    return {
        "selected_genome_id": "genome_a",
        "selected_adapter_library_id": "adapter_a",
        "selected_score_profile_id": "managed_in_design_parameters_dialog",
        "selected_primer3_profile_id": "managed_in_design_parameters_dialog",
        "selected_annotation_mode": "none",
        "selected_sweep_preset": "default",
        "resolved_bowtie2_index_id": "bt2_a",
        "resolved_blast_db_id": "blast_a",
        "source_ready": True,
        "bowtie2_ready": True,
        "blast_ready": True,
    }


class _RuntimeContextStub:
    def __init__(self, history_db_path: str, asset_db_path: str = "") -> None:
        self.history_db_path = history_db_path
        self.asset_db_path = asset_db_path or history_db_path


class _MessageBoxRecorder:
    """Records which buttons a QMessageBox offered and can simulate a click
    without ever entering a real modal event loop. Use via
    `patch("PyQt5.QtWidgets.QMessageBox.exec_", recorder.as_patch_target(), create=True)`
    -- exec_ must be patched with a plain function (not a bare callable
    object) so Python's normal instance-method binding still passes the box
    instance through as the first argument."""

    def __init__(self, click_text: str | None = None) -> None:
        self.click_text = click_text
        self.exec_count = 0
        self.seen_button_texts: list[list[str]] = []

    def as_patch_target(self):
        def fake_exec(box_self) -> int:
            self.exec_count += 1
            texts = [b.text() for b in box_self.buttons()]
            self.seen_button_texts.append(texts)
            if self.click_text:
                for button in box_self.buttons():
                    if button.text() == self.click_text:
                        button.click()
                        return 0
            box_self.reject()
            return 0

        return fake_exec


class _MainWindowStub:
    """A plain (non-QWidget) stand-in for MainWindow. RunSetupTab only ever
    reaches it via self.window(), which is monkeypatched directly onto the
    tab instance in tests -- no real Qt parent/child relationship is
    created, avoiding C++ object lifetime issues in test teardown."""

    def __init__(self, history_db_path: str, asset_db_path: str) -> None:
        self.runtime_context = _RuntimeContextStub(
            history_db_path=history_db_path, asset_db_path=asset_db_path
        )
        self.show_results_tab_for_run = MagicMock()


def _make_main_window_stub(history_db_path: str, asset_db_path: str) -> _MainWindowStub:
    return _MainWindowStub(history_db_path, asset_db_path)


class SingleRunCompletionPromptTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._app = _qt_app()

    def _make_tab_with_run(self, tmp_dir: str, *, run_id: str = "RUN_A"):
        from split_probe_designer.db.asset_db import initialize_asset_db
        from split_probe_designer.db.history_db import create_design_run_skeleton
        from split_probe_designer.ui.tabs.run_setup_tab import RunSetupTab

        db_path = Path(tmp_dir) / "history.sqlite3"
        asset_db_path = Path(tmp_dir) / "assets.sqlite3"
        initialize_asset_db(asset_db_path)
        target = _Target("T1", "GeneA", "ACGT", 4, 4, 0, 0, "ok")
        create_design_run_skeleton(
            db_path,
            run_id=run_id,
            output_dir=Path(tmp_dir) / run_id,
            targets=[target],
            selector_state=_selector_state(),
        )
        main_window_stub = _make_main_window_stub(str(db_path), str(asset_db_path))
        # [P319I] No real Qt parent/child relationship -- self.window() is
        # monkeypatched directly, avoiding C++ object lifetime issues
        # between the tab and a QWidget-based main-window stand-in.
        tab = RunSetupTab(parent=None)
        tab.window = lambda: main_window_stub
        self.addCleanup(tab.close)
        tab._targets = [target]
        tab._active_design_run_id = run_id
        tab._active_design_output_dir = str(Path(tmp_dir) / run_id)
        return tab, main_window_stub

    def test_completion_prompt_appears_exactly_once_on_success(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            tab, main_window_stub = self._make_tab_with_run(tmp_dir)
            recorder = _MessageBoxRecorder(click_text="Keep current results")
            with patch("PyQt5.QtWidgets.QMessageBox.exec_", recorder.as_patch_target(), create=True):
                tab._on_design_run_finished(0, None)
            self.assertEqual(recorder.exec_count, 1)
            self.assertIn("Keep current results", recorder.seen_button_texts[0])
            self.assertIn("Show new results", recorder.seen_button_texts[0])

    def test_keep_current_results_does_not_switch_results(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            tab, main_window_stub = self._make_tab_with_run(tmp_dir)
            recorder = _MessageBoxRecorder(click_text="Keep current results")
            with patch("PyQt5.QtWidgets.QMessageBox.exec_", recorder.as_patch_target(), create=True):
                tab._on_design_run_finished(0, None)
            main_window_stub.show_results_tab_for_run.assert_not_called()

    def test_show_new_results_loads_new_run_id(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            tab, main_window_stub = self._make_tab_with_run(tmp_dir, run_id="RUN_NEW")
            recorder = _MessageBoxRecorder(click_text="Show new results")
            with patch("PyQt5.QtWidgets.QMessageBox.exec_", recorder.as_patch_target(), create=True):
                tab._on_design_run_finished(0, None)
            main_window_stub.show_results_tab_for_run.assert_called_once_with(
                "RUN_NEW", refresh_now=True
            )

    def test_default_button_is_keep_current_results(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            tab, main_window_stub = self._make_tab_with_run(tmp_dir)
            captured_box = {}

            def fake_exec(box_self):
                captured_box["default"] = box_self.defaultButton().text() if box_self.defaultButton() else None
                box_self.reject()
                return 0

            with patch("PyQt5.QtWidgets.QMessageBox.exec_", fake_exec, create=True):
                tab._on_design_run_finished(0, None)
            self.assertEqual(captured_box.get("default"), "Keep current results")

    def test_failed_run_shows_no_completion_prompt(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            tab, main_window_stub = self._make_tab_with_run(tmp_dir)
            recorder = _MessageBoxRecorder()
            with patch("PyQt5.QtWidgets.QMessageBox.exec_", recorder.as_patch_target(), create=True), \
                 patch("PyQt5.QtWidgets.QMessageBox.critical", return_value=None):
                tab._on_design_run_finished(1, None)
            for texts in recorder.seen_button_texts:
                self.assertNotIn("Show new results", texts)
            main_window_stub.show_results_tab_for_run.assert_not_called()

    def test_cancelled_run_shows_no_completion_prompt(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            tab, main_window_stub = self._make_tab_with_run(tmp_dir)
            tab._abort_requested_by_user = True

            def fail_if_called(box_self):
                raise AssertionError("QMessageBox.exec_ must not be called for an aborted run")

            with patch("PyQt5.QtWidgets.QMessageBox.exec_", fail_if_called, create=True):
                tab._on_design_run_finished(1, None)
            main_window_stub.show_results_tab_for_run.assert_not_called()


class BatchCompletionSummaryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._app = _qt_app()

    def _make_batch_tab(self, tmp_dir: str, run_ids: list[str]):
        from split_probe_designer.db.asset_db import initialize_asset_db
        from split_probe_designer.db.history_db import create_design_run_skeleton
        from split_probe_designer.ui.tabs.run_setup_tab import RunSetupTab

        db_path = Path(tmp_dir) / "history.sqlite3"
        asset_db_path = Path(tmp_dir) / "assets.sqlite3"
        initialize_asset_db(asset_db_path)
        targets = []
        for idx, run_id in enumerate(run_ids):
            target = _Target(f"T{idx}", f"Gene{idx}", "ACGT", 4, 4, 0, 0, "ok")
            targets.append(target)
            create_design_run_skeleton(
                db_path,
                run_id=run_id,
                output_dir=Path(tmp_dir) / run_id,
                targets=[target],
                selector_state=_selector_state(),
                batch_id="BATCH_TEST",
                batch_index=idx + 1,
                batch_total=len(run_ids),
            )
        main_window_stub = _make_main_window_stub(str(db_path), str(asset_db_path))
        tab = RunSetupTab(parent=None)
        tab.window = lambda: main_window_stub
        self.addCleanup(tab.close)
        tab._targets = targets
        return tab, main_window_stub

    def test_no_per_target_modal_during_batch(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            tab, main_window_stub = self._make_batch_tab(tmp_dir, ["RUN_B1"])
            tab._batch_active = True
            tab._batch_current_target = tab._targets[0]
            tab._active_design_run_id = "RUN_B1"
            tab._active_design_output_dir = str(Path(tmp_dir) / "RUN_B1")
            # Isolate the per-target completion branch itself: whether the
            # queue is empty (-> finalize) or not (-> launch next target) is
            # covered by other tests. Here we only assert that *this*
            # branch (self._batch_active is True) never shows a modal.
            tab._launch_next_batch_target = lambda: None

            def fail_if_called(box_self):
                raise AssertionError("no modal may appear for an individual batch-target completion")

            with patch("PyQt5.QtWidgets.QMessageBox.exec_", fail_if_called, create=True):
                tab._on_design_run_finished(0, None)
            self.assertEqual(tab._batch_completed_run_ids, ["RUN_B1"])
            main_window_stub.show_results_tab_for_run.assert_not_called()

    def test_batch_summary_appears_once_and_keep_preserves_results(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            tab, main_window_stub = self._make_batch_tab(tmp_dir, ["RUN_B1", "RUN_B2"])
            tab._batch_active = True
            tab._batch_id = "BATCH_TEST"
            tab._batch_completed_run_ids = ["RUN_B1", "RUN_B2"]
            tab._batch_failures = []
            tab._batch_queue = []
            tab._batch_stop_requested = False

            recorder = _MessageBoxRecorder(click_text="Keep current results")
            with patch("PyQt5.QtWidgets.QMessageBox.exec_", recorder.as_patch_target(), create=True):
                tab._finalize_batch_run()

            self.assertEqual(recorder.exec_count, 1)
            self.assertIn("Show latest completed run", recorder.seen_button_texts[0])
            self.assertIn("Open batch results...", recorder.seen_button_texts[0])
            main_window_stub.show_results_tab_for_run.assert_not_called()

    def test_show_latest_completed_run_loads_last_successful_run(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            tab, main_window_stub = self._make_batch_tab(tmp_dir, ["RUN_B1", "RUN_B2"])
            tab._batch_active = True
            tab._batch_id = "BATCH_TEST"
            tab._batch_completed_run_ids = ["RUN_B1", "RUN_B2"]
            tab._batch_failures = []
            tab._batch_queue = []

            recorder = _MessageBoxRecorder(click_text="Show latest completed run")
            with patch("PyQt5.QtWidgets.QMessageBox.exec_", recorder.as_patch_target(), create=True):
                tab._finalize_batch_run()

            main_window_stub.show_results_tab_for_run.assert_called_once_with(
                "RUN_B2", refresh_now=True
            )

    def test_zero_success_batch_omits_show_latest_button(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            tab, main_window_stub = self._make_batch_tab(tmp_dir, ["RUN_B1"])
            tab._batch_active = True
            tab._batch_id = "BATCH_TEST"
            tab._batch_completed_run_ids = []
            tab._batch_failures = ["Gene0"]
            tab._batch_queue = []

            recorder = _MessageBoxRecorder(click_text="Keep current results")
            with patch("PyQt5.QtWidgets.QMessageBox.exec_", recorder.as_patch_target(), create=True):
                tab._finalize_batch_run()

            self.assertNotIn("Show latest completed run", recorder.seen_button_texts[0])
            self.assertIn("Open batch results...", recorder.seen_button_texts[0])
            main_window_stub.show_results_tab_for_run.assert_not_called()

    def test_partial_success_offers_only_successful_run_as_latest(self) -> None:
        with TemporaryDirectory() as tmp_dir:
            tab, main_window_stub = self._make_batch_tab(tmp_dir, ["RUN_B1", "RUN_B2"])
            tab._batch_active = True
            tab._batch_id = "BATCH_TEST"
            tab._batch_completed_run_ids = ["RUN_B1"]
            tab._batch_failures = ["Gene1"]
            tab._batch_queue = []

            recorder = _MessageBoxRecorder(click_text="Show latest completed run")
            with patch("PyQt5.QtWidgets.QMessageBox.exec_", recorder.as_patch_target(), create=True):
                tab._finalize_batch_run()

            main_window_stub.show_results_tab_for_run.assert_called_once_with(
                "RUN_B1", refresh_now=True
            )


class SavedRunsDialogBatchHighlightTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._app = _qt_app()

    def _seed_history(self, tmp_dir: str):
        from split_probe_designer.db.history_db import create_design_run_skeleton

        db_path = Path(tmp_dir) / "history.sqlite3"
        target_a = _Target("T1", "GeneA", "ACGT", 4, 4, 0, 0, "ok")
        target_b = _Target("T2", "GeneB", "ACGT", 4, 4, 0, 0, "ok")
        create_design_run_skeleton(
            db_path,
            run_id="RUN_STANDALONE",
            output_dir=Path(tmp_dir) / "standalone",
            targets=[target_a],
            selector_state=_selector_state(),
        )
        create_design_run_skeleton(
            db_path,
            run_id="RUN_BATCH_1",
            output_dir=Path(tmp_dir) / "batch1",
            targets=[target_b],
            selector_state=_selector_state(),
            batch_id="BATCH_X",
            batch_index=1,
            batch_total=1,
        )
        return str(db_path)

    def test_initial_batch_id_selects_matching_row(self) -> None:
        from split_probe_designer.ui.tabs.results_tab import SavedRunsDialog

        with TemporaryDirectory() as tmp_dir:
            db_path = self._seed_history(tmp_dir)
            dialog = SavedRunsDialog(None, history_db_path=db_path, initial_batch_id="BATCH_X")
            self.addCleanup(dialog.close)
            self.assertEqual(dialog._selected_run_id, "RUN_BATCH_1")
            self.assertIn("BATCH_X", dialog._summary.text())

    def test_no_initial_batch_id_preserves_default_selection(self) -> None:
        from split_probe_designer.ui.tabs.results_tab import SavedRunsDialog

        with TemporaryDirectory() as tmp_dir:
            db_path = self._seed_history(tmp_dir)
            dialog = SavedRunsDialog(None, history_db_path=db_path)
            self.addCleanup(dialog.close)
            # Default (no initial_batch_id): row 0 selected, same as before P319.
            self.assertEqual(dialog._table.currentRow(), 0)
            self.assertNotIn("Highlighted", dialog._summary.text())

    def test_checked_rows_search_and_set_run_id_contracts_unaffected(self) -> None:
        from PyQt5.QtCore import Qt

        from split_probe_designer.ui.tabs.results_tab import SavedRunsDialog

        with TemporaryDirectory() as tmp_dir:
            db_path = self._seed_history(tmp_dir)
            dialog = SavedRunsDialog(None, history_db_path=db_path, initial_batch_id="BATCH_X")
            self.addCleanup(dialog.close)

            # Search still filters by target/gene name, unaffected by the
            # batch highlight.
            dialog._search_edit.setText("GeneA")
            visible = [
                dialog._table.item(row, 1).text()
                for row in range(dialog._table.rowCount())
                if not dialog._table.isRowHidden(row)
            ]
            self.assertEqual(visible, ["RUN_STANDALONE"])
            dialog._search_edit.setText("")

            # Checked-row contract (Append Targets source) still works.
            for row in range(dialog._table.rowCount()):
                if dialog._table.item(row, 1).text() == "RUN_STANDALONE":
                    dialog._table.item(row, 0).setCheckState(Qt.Checked)
            self.assertEqual(dialog._checked_run_ids(), ["RUN_STANDALONE"])

            # Set Run ID still uses the current/highlighted row.
            dialog._accept_set_run_id()
            self.assertEqual(dialog.selected_run_id(), "RUN_BATCH_1")
            self.assertEqual(dialog.selected_action(), "set_run_id")


if __name__ == "__main__":
    unittest.main()
