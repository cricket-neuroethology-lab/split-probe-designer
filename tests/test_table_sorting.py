from __future__ import annotations

import unittest

from split_probe_designer.ui.tabs.table_sorting import (
    SORT_DATETIME,
    SORT_NUMBER,
    SORT_TEXT,
    table_sort_key,
)


class TableSortingTests(unittest.TestCase):
    def test_numeric_sort_key_is_not_string_order(self) -> None:
        values = ["10", "2", "1"]

        self.assertEqual(
            sorted(values, key=lambda value: table_sort_key(value, SORT_NUMBER)),
            ["1", "2", "10"],
        )

    def test_datetime_sort_key_is_not_string_order(self) -> None:
        values = [
            "2026-07-11T09:00:00",
            "2025-12-31T23:59:59",
            "2026-01-01T00:00:00",
        ]

        self.assertEqual(
            sorted(values, key=lambda value: table_sort_key(value, SORT_DATETIME)),
            [
                "2025-12-31T23:59:59",
                "2026-01-01T00:00:00",
                "2026-07-11T09:00:00",
            ],
        )

    def test_text_sort_key_is_case_insensitive(self) -> None:
        values = ["beta", "Alpha", "gamma"]

        self.assertEqual(
            sorted(values, key=lambda value: table_sort_key(value, SORT_TEXT)),
            ["Alpha", "beta", "gamma"],
        )

    def test_empty_values_sort_after_present_values_in_ascending_order(self) -> None:
        values = ["", "2", None, "1"]

        self.assertEqual(
            sorted(values, key=lambda value: table_sort_key(value, SORT_NUMBER)),
            ["1", "2", "", None],
        )


if __name__ == "__main__":
    unittest.main()
