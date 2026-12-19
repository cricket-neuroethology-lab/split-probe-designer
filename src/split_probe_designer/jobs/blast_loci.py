"""Count BLAST-returned alignment loci, without claiming exhaustive search."""
from __future__ import annotations

import math
from collections import defaultdict

POLICY_VERSION = "F5_RETURNED_HSP_LOCI_CONSERVATIVE_OVERLAP_V2"
SUBJECT_REPORT_LIMIT = 10000


def settings(values: dict) -> dict:
    result = {}
    for key in ("perc_identity", "qcov_hsp_perc"):
        value = float(values.get(key, 100))
        if not math.isfinite(value) or not 0 <= value <= 100:
            raise ValueError(f"Invalid BLAST percentage: {key}={value}")
        result[key] = value
    raw = values.get("max_qualifying_loci", 1)
    value = int(raw)
    if isinstance(raw, bool) or float(raw) != value or value < 0:
        raise ValueError("max_qualifying_loci must be a nonnegative integer")
    result["max_qualifying_loci"] = value
    return result


def assess(hits: list[dict], query_lengths: dict[str, int], values: dict) -> dict[str, dict]:
    effective = settings(values)
    grouped = {query: [] for query in query_lengths}
    for hit in hits:
        query = str(hit["target_id"])
        if query not in grouped:
            raise ValueError(f"Unexpected BLAST query: {query}")
        grouped[query].append(hit)
    results = {}
    for query, raw in grouped.items():
        length = query_lengths[query]
        if length <= 0:
            raise ValueError(f"Invalid query length: {query}")
        qualifying = []
        loci = set()
        for raw_index, hit in enumerate(raw):
            start, end = int(hit["query_start_1based"]), int(hit["query_end_1based"])
            if not 1 <= min(start, end) <= max(start, end) <= length:
                raise ValueError(f"BLAST query coordinates outside query: {query}")
            coverage = 100.0 * (abs(end - start) + 1) / length
            identity = float(hit["percent_identity"])
            if not math.isfinite(identity) or not 0 <= identity <= 100:
                raise ValueError(f"Invalid BLAST identity: {query}")
            if identity >= effective["perc_identity"] and coverage >= effective["qcov_hsp_perc"]:
                qualifying.append({"raw_row_index": raw_index, "query_coverage_percent": coverage})
                loci.add((str(hit["reference_name"]), min(int(hit["start_1based"]), int(hit["end_1based"])),
                          max(int(hit["start_1based"]), int(hit["end_1based"])), str(hit["strand"])))
        intervals = defaultdict(list)
        for subject, start, end, strand in loci:
            intervals[(subject, strand)].append((start, end))
        lower = 0
        # Disjoint intervals give a conservative count without merging overlaps.
        for group in intervals.values():
            previous_end = 0
            for start, end in sorted(group, key=lambda interval: (interval[1], interval[0])):
                if start > previous_end:
                    lower += 1
                    previous_end = end
        upper = len(loci)
        limit = effective["max_qualifying_loci"]
        saturated = len({h["reference_name"] for h in raw}) >= SUBJECT_REPORT_LIMIT
        if lower > limit:
            decision, reason = "REJECT", "qualifying_loci_exceed_maximum"
        elif upper > limit:
            # OD-02: distinct returned genomic intervals cannot be treated as a
            # unique binding locus merely because they overlap.  This is a
            # scientifically conclusive conservative rejection, not a blanket
            # conversion of other INDETERMINATE states.
            decision, reason = "REJECT", "overlapping_nonidentical_loci_conservative_reject"
        elif saturated:
            decision, reason = "INDETERMINATE", "subject_reporting_limit_reached"
        else:
            decision, reason = "PASS", "returned_qualifying_loci_within_maximum"
        results[query] = {
            "query_id": query, "query_length": length, "policy_version": POLICY_VERSION,
            "effective_settings": effective, "raw_hsp_count": len(raw),
            "qualifying_hsp_count": len(qualifying), "qualifying_genomic_locus_count": upper,
            "qualifying_hsp_evidence": qualifying,
            "locus_count_lower_bound": lower, "loci": [list(key) for key in sorted(loci)],
            "overlap_ambiguity": lower != upper, "subject_report_limit": SUBJECT_REPORT_LIMIT,
            "report_limit_reached": saturated, "decision": decision, "reason": reason,
            "interpretation": "conditional_on_BLAST_returned_HSPs", "on_target_assigned": False,
        }
    return results
