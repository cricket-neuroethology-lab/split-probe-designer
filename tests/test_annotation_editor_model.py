from __future__ import annotations

import unittest
from dataclasses import dataclass
from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory

from split_probe_designer.ui.dialogs.annotation_editor_model import (
    normalize_editor_annotation_rows,
)


@dataclass
class _Target:
    target_id: str
    target_name: str
    length: int


class AnnotationEditorModelTests(unittest.TestCase):
    def test_normalizes_known_and_custom_annotation_types(self) -> None:
        rows = normalize_editor_annotation_rows(
            [
                {
                    "annotation_type": "ORF",
                    "start_1based": "1",
                    "end_1based": "10",
                    "label": "main",
                },
                {
                    "annotation_type": "enhancer_like_region",
                    "start_1based": "20",
                    "end_1based": "30",
                    "label": "",
                },
            ],
            target_id="T001",
            target_length=100,
        )

        self.assertEqual([row["annotation_type"] for row in rows], ["ORF", "enhancer_like_region"])
        self.assertEqual([row["sort_order"] for row in rows], [1, 2])

    def test_empty_save_payload_is_valid_clear_operation(self) -> None:
        self.assertEqual(
            normalize_editor_annotation_rows([], target_id="T001", target_length=100),
            [],
        )

    def test_rejects_bad_editor_rows(self) -> None:
        with self.assertRaisesRegex(ValueError, "annotation_type"):
            normalize_editor_annotation_rows(
                [{"annotation_type": "", "start_1based": "1", "end_1based": "2"}],
                target_id="T001",
                target_length=100,
            )
        with self.assertRaisesRegex(ValueError, "exceeds target length"):
            normalize_editor_annotation_rows(
                [{"annotation_type": "ORF", "start_1based": "1", "end_1based": "101"}],
                target_id="T001",
                target_length=100,
            )

    def test_dialog_smoke_when_pyqt6_is_available(self) -> None:
        if find_spec("PyQt6") is None:
            self.skipTest("PyQt6 is not installed in this Python environment")

        from PyQt6.QtWidgets import QApplication

        from split_probe_designer.ui.dialogs.annotation_editor_dialog import AnnotationEditorDialog

        app = QApplication.instance() or QApplication([])
        with TemporaryDirectory() as tmp_dir:
            dialog = AnnotationEditorDialog(
                db_path=Path(tmp_dir) / "assets.sqlite3",
                targets=[_Target("T001", "target 1", 100), _Target("T002", "target 2", 50)],
            )
            self.assertEqual(dialog.target_combo.count(), 2)
            dialog._add_empty_row()
            self.assertEqual(dialog.table.rowCount(), 1)
        app.processEvents()


if __name__ == "__main__":
    unittest.main()
