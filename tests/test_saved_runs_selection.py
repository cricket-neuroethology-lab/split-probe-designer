from __future__ import annotations

import unittest

from split_probe_designer.ui.tabs.saved_runs_selection import (
    resolve_append_target_run_ids,
    resolve_set_run_id,
)


class SavedRunsSelectionTests(unittest.TestCase):
    def test_append_targets_uses_checked_rows_not_highlighted_row(self) -> None:
        self.assertEqual(
            resolve_append_target_run_ids(["run-A", "run-B"], current_run_id="run-C"),
            ["run-A", "run-B"],
        )

    def test_append_targets_does_not_fallback_to_highlighted_row(self) -> None:
        self.assertEqual(
            resolve_append_target_run_ids([], current_run_id="run-C"),
            [],
        )

    def test_append_targets_single_checked_row(self) -> None:
        self.assertEqual(
            resolve_append_target_run_ids(["run-A"], current_run_id="run-C"),
            ["run-A"],
        )

    def test_append_targets_deduplicates_checked_runs_in_table_order(self) -> None:
        self.assertEqual(
            resolve_append_target_run_ids(["run-A", "run-B", "run-A", "", "run-C"]),
            ["run-A", "run-B", "run-C"],
        )

    def test_set_run_id_keeps_current_row_contract(self) -> None:
        self.assertEqual(resolve_set_run_id("  run-C  "), "run-C")


if __name__ == "__main__":
    unittest.main()
