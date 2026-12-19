import unittest
from unittest.mock import patch

from split_probe_designer.jobs.blast_loci import POLICY_VERSION, assess


QUERY = "candidate__L__LEN25"


def hit(start=1, end=25, *, reference="chr1", strand="plus", query_end=25):
    return {
        "target_id": QUERY,
        "reference_name": reference,
        "start_1based": start,
        "end_1based": end,
        "strand": strand,
        "query_start_1based": 1,
        "query_end_1based": query_end,
        "percent_identity": 100,
        "alignment_length": abs(end - start) + 1,
        "mismatch_count": 0,
        "gapopen_count": 0,
    }


def decision(rows, **settings):
    return assess(rows, {QUERY: 25}, settings)[QUERY]


class OD02ConservativeBlastPolicyTests(unittest.TestCase):
    def test_policy_identity_is_explicit(self):
        self.assertEqual(POLICY_VERSION, "F5_RETURNED_HSP_LOCI_CONSERVATIVE_OVERLAP_V2")

    def test_unique_locus_pass_is_unchanged(self):
        result = decision([hit()])
        self.assertEqual((result["decision"], result["reason"]), (
            "PASS", "returned_qualifying_loci_within_maximum"))

    def test_disjoint_multiple_loci_keep_existing_reject(self):
        result = decision([hit(), hit(100, 124)])
        self.assertEqual((result["decision"], result["reason"]), (
            "REJECT", "qualifying_loci_exceed_maximum"))

    def test_overlapping_nonidentical_intervals_use_distinct_reason(self):
        result = decision([hit(), hit(2, 26)])
        self.assertTrue(result["overlap_ambiguity"])
        self.assertEqual(result["locus_count_lower_bound"], 1)
        self.assertEqual(result["qualifying_genomic_locus_count"], 2)
        self.assertEqual((result["decision"], result["reason"]), (
            "REJECT", "overlapping_nonidentical_loci_conservative_reject"))

    def test_identical_interval_deduplication_is_unchanged(self):
        result = decision([hit(), hit()])
        self.assertFalse(result["overlap_ambiguity"])
        self.assertEqual(result["qualifying_genomic_locus_count"], 1)
        self.assertEqual(result["decision"], "PASS")

    def test_different_reference_and_strand_keep_existing_reject(self):
        for second in (hit(reference="chr2"), hit(strand="minus")):
            with self.subTest(second=second):
                result = decision([hit(), second])
                self.assertEqual((result["decision"], result["reason"]), (
                    "REJECT", "qualifying_loci_exceed_maximum"))

    def test_report_limit_remains_indeterminate_when_no_reject_is_proven(self):
        with patch("split_probe_designer.jobs.blast_loci.SUBJECT_REPORT_LIMIT", 1):
            result = decision([hit()])
        self.assertEqual((result["decision"], result["reason"]), (
            "INDETERMINATE", "subject_reporting_limit_reached"))

    def test_malformed_or_incomplete_rows_fail_closed(self):
        malformed = hit(query_end=26)
        with self.assertRaises(ValueError):
            decision([malformed])
        incomplete = hit()
        del incomplete["strand"]
        with self.assertRaises(KeyError):
            decision([incomplete])

    def test_other_indeterminate_state_is_not_blanket_rejected(self):
        with patch("split_probe_designer.jobs.blast_loci.SUBJECT_REPORT_LIMIT", 1):
            result = decision([hit()], max_qualifying_loci=2)
        self.assertEqual(result["decision"], "INDETERMINATE")


if __name__ == "__main__":
    unittest.main()
