from __future__ import annotations

import unittest

from split_probe_designer.ui.tabs.audit_presentation import (
    format_audit_status,
    format_hit_count,
    format_kind_label,
    hits_from_audit_row,
    normalize_hit_row,
    normalize_hit_rows,
    pair_summary_sides,
    sequence_asset_summary_rows,
)


class SequenceAssetSummaryModelTests(unittest.TestCase):
    def test_status_genome_and_hit_count_convert_to_display_values(self) -> None:
        audit_row = {"total_hit_count": 21}
        rows = dict(
            sequence_asset_summary_rows(
                genome_label="Gbim_ASM5650659v1",
                asset_display_name="P1S41",
                asset_kind="adaptor_5p",
                audit_row=audit_row,
            )
        )
        self.assertEqual(rows["Genome"], "Gbim_ASM5650659v1")
        self.assertEqual(rows["Status"], "FAIL")
        self.assertEqual(rows["Asset"], "P1S41")
        self.assertEqual(rows["Role"], "5' adaptor")
        self.assertEqual(rows["Hits"], "21")

    def test_zero_hits_is_pass(self) -> None:
        audit_row = {"total_hit_count": 0}
        self.assertEqual(format_audit_status(audit_row), "PASS")
        self.assertEqual(format_hit_count(audit_row), "0")

    def test_unmapped_kind_falls_back_to_raw_value(self) -> None:
        self.assertEqual(format_kind_label("custom_kind"), "custom_kind")
        self.assertEqual(format_kind_label(""), "-")


class PairSummaryModelTests(unittest.TestCase):
    def test_5p_and_3p_do_not_cross_over(self) -> None:
        left_audit = {"total_hit_count": 21}
        right_audit = {"total_hit_count": 14}
        sides = pair_summary_sides(
            left_label="P1A161",
            left_audit=left_audit,
            right_label="P2A161",
            right_audit=right_audit,
        )
        self.assertEqual(sides["5'"]["asset"], "P1A161")
        self.assertEqual(sides["5'"]["hits"], "21")
        self.assertEqual(sides["5'"]["status"], "FAIL")
        self.assertEqual(sides["3'"]["asset"], "P2A161")
        self.assertEqual(sides["3'"]["hits"], "14")
        self.assertEqual(sides["3'"]["status"], "FAIL")

    def test_pass_side_is_distinguished_from_fail_side(self) -> None:
        sides = pair_summary_sides(
            left_label="A",
            left_audit={"total_hit_count": 0},
            right_label="B",
            right_audit={"total_hit_count": 5},
        )
        self.assertEqual(sides["5'"]["status"], "PASS")
        self.assertEqual(sides["3'"]["status"], "FAIL")


class HitTableNormalizationTests(unittest.TestCase):
    def test_hit_record_converts_to_table_row(self) -> None:
        hit = {
            "sseqid": "contig_7",
            "pident": 97.345,
            "qcovhsp": 88.0,
            "sstart": 120,
            "send": 140,
            "mismatch": 2,
        }
        row = normalize_hit_row(hit)
        self.assertEqual(row["sequence"], "contig_7")
        self.assertEqual(row["identity"], "97.3")
        self.assertEqual(row["coverage"], "88.0")
        self.assertEqual(row["position"], "120-140")
        self.assertEqual(row["mismatch"], "2")
        self.assertNotIn("side", row)

    def test_side_tag_is_included_only_when_requested(self) -> None:
        hit = {"sseqid": "c1", "pident": 100.0, "qcovhsp": 100.0, "sstart": 1, "send": 10, "mismatch": 0}
        rows = normalize_hit_rows([hit], side="5'")
        self.assertEqual(rows[0]["side"], "5'")

    def test_missing_position_fields_render_as_dash(self) -> None:
        row = normalize_hit_row({"sseqid": "c1"})
        self.assertEqual(row["position"], "-")
        self.assertEqual(row["identity"], "-")
        self.assertEqual(row["mismatch"], "-")


class NoHitCaseTests(unittest.TestCase):
    def test_zero_hits_returns_empty_hit_list(self) -> None:
        audit_row = {"total_hit_count": 0, "summary_json": {"hits": []}}
        self.assertEqual(hits_from_audit_row(audit_row), [])

    def test_missing_summary_json_returns_empty_hit_list(self) -> None:
        self.assertEqual(hits_from_audit_row({"total_hit_count": 0}), [])


class MissingOrLegacyAuditDataTests(unittest.TestCase):
    def test_none_audit_row_does_not_crash(self) -> None:
        self.assertEqual(format_audit_status(None), "NOT AUDITED")
        self.assertEqual(format_hit_count(None), "-")
        self.assertEqual(hits_from_audit_row(None), [])

    def test_non_dict_audit_row_does_not_crash(self) -> None:
        self.assertEqual(format_audit_status("garbage"), "NOT AUDITED")
        self.assertEqual(hits_from_audit_row(["not", "a", "dict"]), [])

    def test_malformed_summary_json_string_degrades_to_no_hits(self) -> None:
        audit_row = {"summary_json": "{not valid json"}
        self.assertEqual(hits_from_audit_row(audit_row), [])

    def test_summary_json_as_json_string_is_parsed(self) -> None:
        audit_row = {"summary_json": '{"hits": [{"sseqid": "c1", "pident": 100.0}]}'}
        hits = hits_from_audit_row(audit_row)
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0]["sseqid"], "c1")

    def test_non_numeric_total_hit_count_does_not_crash(self) -> None:
        self.assertEqual(format_audit_status({"total_hit_count": "not-a-number"}), "PASS")


if __name__ == "__main__":
    unittest.main()
