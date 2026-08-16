from __future__ import annotations

import unittest

from split_probe_designer.io.annotation_csv import (
    annotation_rows_to_csv_text,
    parse_annotation_csv_text,
)


class AnnotationCsvTests(unittest.TestCase):
    def test_valid_csv_allows_multiple_and_overlapping_annotations(self) -> None:
        csv_text = (
            "target_id,annotation_type,start_1based,end_1based,label\n"
            "T001,UTR5,1,20,leader\n"
            "T001,ORF,15,80,coding\n"
            "T002,custom,5,10,site A\n"
        )

        rows, warnings = parse_annotation_csv_text(
            csv_text,
            target_lengths={"T001": 100, "T002": 50},
        )

        self.assertEqual(len(rows), 3)
        self.assertEqual(rows[1]["annotation_type"], "ORF")
        self.assertEqual(rows[1]["sort_order"], 2)
        self.assertEqual(len(warnings), 1)

    def test_rejects_unknown_target_id(self) -> None:
        csv_text = (
            "target_id,annotation_type,start_1based,end_1based,label\n"
            "missing,ORF,1,10,\n"
        )

        with self.assertRaisesRegex(ValueError, "unknown target_id"):
            parse_annotation_csv_text(csv_text, target_lengths={"T001": 100})

    def test_rejects_out_of_range_interval(self) -> None:
        csv_text = (
            "target_id,annotation_type,start_1based,end_1based,label\n"
            "T001,ORF,1,101,\n"
        )

        with self.assertRaisesRegex(ValueError, "exceeds target length"):
            parse_annotation_csv_text(csv_text, target_lengths={"T001": 100})

    def test_rejects_invalid_type_and_interval_order(self) -> None:
        invalid_type = (
            "target_id,annotation_type,start_1based,end_1based,label\n"
            "T001,bad,1,10,\n"
        )
        with self.assertRaisesRegex(ValueError, "annotation_type"):
            parse_annotation_csv_text(invalid_type, target_lengths={"T001": 100})

        invalid_order = (
            "target_id,annotation_type,start_1based,end_1based,label\n"
            "T001,ORF,20,10,\n"
        )
        with self.assertRaisesRegex(ValueError, "start_1based"):
            parse_annotation_csv_text(invalid_order, target_lengths={"T001": 100})

    def test_export_uses_fixed_contract_columns(self) -> None:
        text = annotation_rows_to_csv_text(
            [
                {
                    "target_id": "T001",
                    "annotation_type": "exon",
                    "start_1based": 3,
                    "end_1based": 8,
                    "label": "exon 1",
                }
            ]
        )

        self.assertTrue(
            text.startswith("target_id,annotation_type,start_1based,end_1based,label,exclude_design\n")
        )
        self.assertIn("T001,exon,3,8,exon 1,0\n", text)

    def test_export_round_trips_exclude_design_flag(self) -> None:
        text = annotation_rows_to_csv_text(
            [
                {
                    "target_id": "T001",
                    "annotation_type": "exon",
                    "start_1based": 3,
                    "end_1based": 8,
                    "label": "exon 1",
                    "exclude_design": True,
                }
            ]
        )
        self.assertIn("T001,exon,3,8,exon 1,1\n", text)

    def test_import_parses_optional_exclude_design_column(self) -> None:
        csv_text = (
            "target_id,annotation_type,start_1based,end_1based,label,exclude_design\n"
            "T001,UTR5,1,20,leader,1\n"
            "T001,ORF,15,80,coding,\n"
        )
        rows, _warnings = parse_annotation_csv_text(csv_text, target_lengths={"T001": 100})
        self.assertTrue(rows[0]["exclude_design"])
        self.assertFalse(rows[1]["exclude_design"])

    def test_import_defaults_exclude_design_false_when_column_absent(self) -> None:
        csv_text = (
            "target_id,annotation_type,start_1based,end_1based,label\n"
            "T001,UTR5,1,20,leader\n"
        )
        rows, _warnings = parse_annotation_csv_text(csv_text, target_lengths={"T001": 100})
        self.assertFalse(rows[0]["exclude_design"])


if __name__ == "__main__":
    unittest.main()
