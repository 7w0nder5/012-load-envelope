from copy import deepcopy
from fractions import Fraction
from itertools import product
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from examples.demo import study
from examples.mix_shift import experiment
from load_envelope.__main__ import gate
from load_envelope.study import EvidenceError, analyze, extreme_mix, parse_strata

ROOT = Path(__file__).resolve().parents[1]


class StudyTests(unittest.TestCase):
    def test_mix_shift_counterexample_is_a_distinct_simulation(self):
        result = experiment()
        self.assertEqual(result["evidence"], "synthetic_discrete_event")
        self.assertEqual(len(result["blocks"]), 3)
        for row in result["blocks"]:
            self.assertGreater(row["reweighted_pass_bps"], row["new_simulation_pass_bps"])

    def test_mix_optimum_against_exhaustive_grid(self):
        raw = study()["design"]["strata"]
        raw["medium"] = dict(raw["short"], min_share_bps=1000, max_share_bps=4000)
        strata = parse_strata(raw)
        for ratios in ({"long": Fraction(1, 3), "medium": Fraction(3, 7), "short": Fraction(1)},
                       {"long": Fraction(1), "medium": Fraction(0), "short": Fraction(1)}):
            points = []
            keys = sorted(strata)
            for weights in product(*(range(strata[k].min_share_bps, strata[k].max_share_bps + 1, 1000)
                                     for k in keys)):
                if sum(weights) == 10_000:
                    points.append(sum(w * ratios[k] for w, k in zip(weights, keys)))
            for maximize, bound in ((False, min(points)), (True, max(points))):
                score, witness = extreme_mix(ratios, strata, maximize)
                self.assertEqual(score, bound)
                self.assertEqual(sum(witness.values()), 10_000)
                self.assertTrue(all(strata[k].min_share_bps <= w <= strata[k].max_share_bps
                                    for k, w in witness.items()))

    def test_synthetic_composition_trap_and_grid_gaps(self):
        report = analyze(study())
        edge, steady = (report["systems"][key] for key in ("edge", "steady"))
        self.assertEqual(edge["observed_grid_rate_mrps"], 1000)
        self.assertEqual(steady["observed_grid_rate_mrps"], 2000)
        self.assertEqual([p["status"] for p in edge["points"]], ["pass", "fail", "pass"])
        self.assertFalse(edge["points"][2]["in_observed_pass_prefix"])
        middle = edge["points"][1]
        self.assertEqual(middle["worst_pass_bps_floor"], 8400)
        self.assertEqual(middle["limiting_block"], "repeat-b")
        block = middle["blocks"][1]
        self.assertEqual(block["best_mix"]["pass_bps_floor"], 9600)
        self.assertEqual(block["worst_mix"]["share_bps"], {"long": 8000, "short": 2000})
        self.assertEqual(block["strata"]["long"]["attempts"], 20)
        self.assertEqual(block["strata"]["long"]["errors"], 4)
        self.assertEqual(steady["points"][2]["missing_blocks"], ["repeat-c"])

    def test_gate_no_interpolation_or_synthetic_pass_by_default(self):
        report = analyze(study())
        self.assertEqual(gate(report, "steady", 2000, False), ("synthetic_evidence", 2))
        self.assertEqual(gate(report, "steady", 2000, True), ("pass", 0))
        self.assertEqual(gate(report, "steady", 4000, True), ("incomplete", 2))
        self.assertEqual(gate(report, "edge", 4000, True), ("fail", 1))
        with self.assertRaisesRegex(EvidenceError, "not in planned grid"):
            gate(report, "steady", 1500, True)

    def test_protocol_mismatch_duplicate_run_and_silent_row_loss(self):
        for mutate, error in (
            (lambda raw: raw["runs"][0].update(protocol="another-protocol"), "protocol ID"),
            (lambda raw: raw["runs"].append(raw["runs"][0]), "duplicate planned run"),
            (lambda raw: raw["runs"][0]["requests"].pop(), "scheduled_attempts"),
        ):
            with self.subTest(error=error):
                raw = study()
                mutate(raw)
                with self.assertRaisesRegex(EvidenceError, error):
                    analyze(raw)

    def test_invalid_mixture(self):
        raw = study()
        for row in raw["design"]["strata"].values():
            row.update(min_share_bps=5100)
        with self.assertRaisesRegex(EvidenceError, "infeasible"):
            analyze(raw)

    def test_arrival_rate_shortfall_makes_evidence_incomplete(self):
        raw = study()
        raw["runs"][0]["window_ms"] += 1
        first = analyze(raw)["systems"]["edge"]["points"][0]
        self.assertEqual(first["status"], "incomplete")
        self.assertIn("arrival_rate_outside_tolerance", first["blocks"][0]["gaps"])

    def test_absent_low_rate_block_cannot_be_skipped(self):
        raw = study()
        raw["runs"].pop(0)
        edge = analyze(raw)["systems"]["edge"]
        self.assertIsNone(edge["observed_grid_rate_mrps"])
        self.assertEqual(edge["points"][0]["missing_blocks"], ["repeat-a"])
        self.assertEqual(edge["points"][2]["status"], "pass")
        self.assertFalse(edge["points"][2]["in_observed_pass_prefix"])

    def test_exact_latency_boundaries_pass(self):
        raw = study()
        raw["design"]["strata"]["short"].update(max_ttft_ms=250, max_e2e_ms=670, max_tpot_ms=60)
        raw["runs"][0]["requests"][0].update(ttft_ms=250, e2e_ms=670, output_tokens=8)
        short = analyze(raw)["systems"]["edge"]["points"][0]["blocks"][0]["strata"]["short"]
        self.assertEqual(short["compliant"], 20)

    def test_underrepresented_class_is_not_silently_reweighted(self):
        raw = study()
        raw["runs"][0]["requests"][0].update(stratum="long")
        point = analyze(raw)["systems"]["edge"]["points"][0]
        self.assertEqual(point["status"], "incomplete")
        self.assertEqual(point["blocks"][0]["gaps"], ["insufficient_stratum:short"])

    def test_joint_latency_and_minimum_output_not_aggregate_marginals(self):
        raw = study()
        rows = raw["runs"][0]["requests"]
        rows[0].update(ttft_ms=251)
        rows[1].update(e2e_ms=1700)
        rows[2].update(output_tokens=1)
        result = analyze(raw)["systems"]["edge"]["points"][0]["blocks"][0]["strata"]["short"]
        self.assertEqual(result["ttft_misses"], 1)
        self.assertEqual(result["tpot_misses"], 1)
        self.assertEqual(result["short_outputs"], 1)
        self.assertEqual(result["compliant"], 17)

    def test_run_order_does_not_change_analysis(self):
        raw = study()
        permuted = deepcopy(raw)
        permuted["runs"].reverse()
        for row in permuted["runs"]:
            row["requests"].reverse()
        self.assertEqual(analyze(raw), analyze(permuted))

    def test_cli_uses_distinct_failure_channels(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "study.json"
            path.write_text(json.dumps(study()), encoding="utf-8")
            cmd = [sys.executable, "-m", "load_envelope", str(path)]
            args = ["--gate-system", "edge", "--gate-rate-mrps", "4000", "--allow-synthetic-gate"]
            result = subprocess.run(cmd + args, cwd=ROOT, capture_output=True, timeout=10)
            self.assertEqual(result.returncode, 1, result.stderr)
            self.assertEqual(json.loads(result.stdout)["gate"]["status"], "fail")
            self.assertFalse(result.stderr)
            result = subprocess.run(cmd + ["--format", "markdown"], cwd=ROOT, capture_output=True, timeout=10)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn(b"8400", result.stdout)
            path.write_text('{"runs": [], "runs": []}', encoding="utf-8")
            result = subprocess.run(cmd, cwd=ROOT, capture_output=True, timeout=10)
            self.assertEqual(result.returncode, 2)
            self.assertFalse(result.stdout)
            self.assertIn(b"duplicate JSON member", result.stderr)
