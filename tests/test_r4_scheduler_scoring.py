import itertools
import math
import random
import unittest

from split_probe_designer.jobs import design_run_stub as worker


def _row(candidate_id, start, end, weight):
    return {
        "candidate_id": candidate_id,
        "target_id": "T1",
        "tile_start_1based": start,
        "tile_end_1based": end,
        "selection_score": weight,
        "subset_weight": weight,
        "subset_penalty": 100.0 - weight,
    }


def _brute_force_weight(rows):
    best = 0.0
    for size in range(len(rows) + 1):
        for selected in itertools.combinations(rows, size):
            if all(a["tile_end_1based"] < b["tile_start_1based"]
                   or b["tile_end_1based"] < a["tile_start_1based"]
                   for a, b in itertools.combinations(selected, 2)):
                best = max(best, sum(float(row["subset_weight"]) for row in selected))
    return best


class R4ClosedIntervalAndScoringTests(unittest.TestCase):
    def test_touching_closed_intervals_conflict_but_adjacent_do_not(self):
        touching = [_row("A", 1, 50, 10), _row("B", 50, 100, 11)]
        adjacent = [_row("A", 1, 50, 10), _row("B", 51, 100, 11)]
        self.assertEqual([row["candidate_id"] for row in worker._weighted_interval_schedule_rows(touching)], ["B"])
        self.assertEqual([row["candidate_id"] for row in worker._weighted_interval_schedule_rows(adjacent)], ["A", "B"])

    def test_seeded_scheduler_matches_closed_interval_brute_force(self):
        rng = random.Random(20261012)
        cases = 500
        for case in range(cases):
            rows = []
            for index in range(rng.randint(0, 9)):
                start = rng.randint(1, 30)
                end = start + rng.randint(0, 10)
                rows.append(_row(f"C{case:03d}_{index:02d}", start, end, rng.randint(-2, 20)))
            selected = worker._weighted_interval_schedule_rows(rows)
            observed = sum(float(row["subset_weight"]) for row in selected)
            self.assertEqual(observed, _brute_force_weight(rows), msg=f"case={case} rows={rows}")
            for left, right in itertools.combinations(selected, 2):
                self.assertTrue(left["tile_end_1based"] < right["tile_start_1based"]
                                or right["tile_end_1based"] < left["tile_start_1based"])

    def test_weighted_mean_is_scale_invariant_for_subnormal_weights(self):
        qualities = {"tm": .25, "primer3": .75, "repeat": .5}
        base = {"tm": 1.0, "primer3": 3.0, "repeat": 2.0}
        subnormal = {key: value * math.ulp(0.0) for key, value in base.items()}
        ordinary = worker._weighted_final_score(qualities, base, mandatory_components=())
        tiny = worker._weighted_final_score(qualities, subnormal, mandatory_components=())
        self.assertEqual(tiny[:2], ordinary[:2])
        self.assertEqual(tiny[2], subnormal)

    def test_single_positive_weight_and_empty_selection(self):
        self.assertEqual(
            worker._weighted_final_score(
                {"tm": .8, "primer3": .1}, {"tm": math.ulp(0.0), "primer3": 0.0},
                mandatory_components=(),
            )[:2],
            (True, 80.0),
        )
        self.assertEqual(worker._weighted_interval_schedule_rows([]), [])


if __name__ == "__main__":
    unittest.main()
