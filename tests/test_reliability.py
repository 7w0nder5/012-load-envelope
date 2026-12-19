from fractions import Fraction
from math import comb
import unittest

from examples.demo import study
from examples.dependence_stress import stress
from evidence_fixture import v2
from load_envelope.__main__ import gate, markdown
from load_envelope.plan_reliability import plan
from load_envelope.reliability import (analyze_reliability, lower_bound_bps,
                                      minimum_perfect_repeats, upper_tail)
from load_envelope.study import EvidenceError, analyze


def enumerated_upper_tail(n, k, p_bps):
    return Fraction(sum(comb(n, i) * p_bps**i * (10_000 - p_bps)**(n - i)
                        for i in range(k, n + 1)), 10_000**n)


def enumerated_lower_bound(n, successes, tail_alpha):
    if not successes:
        return 0
    lo, hi = 0, 10_000
    while lo + 1 < hi:
        mid = (lo + hi) // 2
        if enumerated_upper_tail(n, successes, mid) <= tail_alpha:
            lo = mid
        else:
            hi = mid
    return lo


class ReliabilityTests(unittest.TestCase):
    def test_analytic_stress_exposes_repeat_dependence(self):
        result = stress()
        self.assertLessEqual(result["iid_noncoverage_bps_floor"], 500)
        self.assertGreaterEqual(result["shared_state_noncoverage_bps_floor"], 5000)

    def test_tail_against_hand_computed_binomial(self):
        self.assertEqual(upper_tail(4, 3, 5000), Fraction(5, 16))
        self.assertEqual(upper_tail(4, 0, 0), 1)
        self.assertEqual(upper_tail(4, 4, 10_000), 1)
        self.assertEqual(upper_tail(4, 4, 0), 0)

    def test_optimized_tail_matches_original_enumeration(self):
        for n in (0, 1, 2, 3, 7, 16, 40):
            for k in range(n + 2):
                for p_bps in (0, 1, 999, 5000, 9001, 9999, 10_000):
                    self.assertEqual(upper_tail(n, k, p_bps),
                                     enumerated_upper_tail(n, k, p_bps),
                                     (n, k, p_bps))

    def test_optimized_bounds_match_original_enumeration(self):
        for n in (2, 7, 17, 40):
            for successes in sorted({0, 1, n // 2, n, n + 1}):
                for alpha in (Fraction(1, 10), Fraction(1, 240), Fraction(1, 10_000)):
                    self.assertEqual(lower_bound_bps(n, successes, alpha),
                                     enumerated_lower_bound(n, successes, alpha),
                                     (n, successes, alpha))

    def test_quantized_bounds_are_conservative(self):
        alpha = Fraction(1, 40)
        for n in (2, 3, 10, 30, 200):
            for k in (1, n // 2, n):
                lower = lower_bound_bps(n, k, alpha)
                self.assertLessEqual(upper_tail(n, k, lower), alpha)
                self.assertGreater(upper_tail(n, k, lower + 1), alpha)

    def test_exact_coverage_for_grid_of_truths(self):
        alpha = Fraction(1, 40)
        for n in (2, 5, 10, 20):
            bounds = [(lower_bound_bps(n, k, alpha), 10_000 - lower_bound_bps(n, n - k, alpha))
                      for k in range(n + 1)]
            for truth in range(0, 10_001, 125):
                miss = sum(comb(n, k) * truth**k * (10_000 - truth)**(n - k)
                           for k, (lo, hi) in enumerate(bounds) if not lo <= truth <= hi)
                self.assertLessEqual(Fraction(miss, 10_000**n), 2 * alpha)

    def test_three_all_pass_repeats_not_enough_for_production_gate(self):
        report = analyze_reliability(analyze(v2()), 9000, 500, assume_independent=True)
        self.assertEqual(report["reliability"]["planned_cells"], 6)
        self.assertEqual(report["reliability"]["per_tail_alpha"], {"numerator": 1, "denominator": 240})
        self.assertIsNotNone(report["reliability"]["min_all_pass_repeats_within_200"])
        self.assertEqual(gate(report, "steady", 2000, True), ("inconclusive", 2))
        self.assertEqual(gate(report, "steady", 4000, True), ("incomplete", 2))
        self.assertIn("Independent-run reliability", markdown(dict(report, study_sha256="test")))

    def test_all_pass_planning_floor(self):
        alpha = Fraction(1, 240)
        n = minimum_perfect_repeats(9000, alpha)
        self.assertLessEqual(Fraction(9, 10)**n, alpha)
        self.assertGreater(Fraction(9, 10)**(n - 1), alpha)
        self.assertIsNone(minimum_perfect_repeats(9999, alpha))

    def test_power_planner_distinguishes_combined_gate(self):
        report = plan(9000, 500, 6, 9900, [4, 100, 150])
        few, medium, large = report["rows"]
        self.assertIsNone(few["min_passing_repeats"])
        self.assertEqual(few["combined_gate_power_bps_floor"], 0)
        self.assertLess(medium["combined_gate_power_bps_floor"], medium["reliability_only_power_bps_floor"])
        self.assertLess(large["combined_gate_power_bps_floor"], medium["combined_gate_power_bps_floor"])
        n = report["min_all_pass_repeats_within_200"]
        self.assertEqual(n, 53)

    def test_requires_v2_and_explicit_independence_before_inference(self):
        with self.assertRaisesRegex(EvidenceError, "schema v2"):
            analyze_reliability(analyze(study()), 9000, 500, assume_independent=True)
        with self.assertRaisesRegex(EvidenceError, "explicit independent"):
            analyze_reliability(analyze(v2()), 9000, 500)

    def test_renamed_duplicate_capture_cannot_increase_sample_size(self):
        raw = v2()
        before, after = raw["runs"][:2]
        after["requests"] = [dict(row, id=f"renamed-{i}")
                             for i, row in enumerate(reversed(before["requests"]))]
        with self.assertRaisesRegex(EvidenceError, "identical capture"):
            analyze_reliability(analyze(raw), 9000, 500, assume_independent=True)

    def test_reliability_cannot_override_observed_failure(self):
        report = analyze_reliability(analyze(v2()), 1000, 500, assume_independent=True)
        for p in report["systems"]["edge"]["points"]:
            p["reliability"]["status"] = "pass"
        self.assertEqual(gate(report, "edge", 2000, True), ("fail", 1))
