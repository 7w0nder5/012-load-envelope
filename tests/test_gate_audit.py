"""Regression checks at the public CLI boundary, including negative evidence."""

from copy import deepcopy
import csv
import hashlib
import io
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from evidence_fixture import v2
from examples.measure_independent import bind_environment
from load_envelope.__main__ import gate
from load_envelope.mix_validate import compare
from load_envelope.paired import contrast
from load_envelope.provenance import verify_environment
from load_envelope.study import analyze, EvidenceError

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data" / "local"


class GateAudit(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.folder = Path(directory.name)

    def save(self, name, obj):
        path = self.folder / name
        path.write_text(json.dumps(obj, sort_keys=True, indent=2), encoding="utf-8")
        return path

    def cli(self, study, *options, module="load_envelope", code=0):
        result = subprocess.run([sys.executable, "-B", "-m", module, str(study), *map(str, options)],
                                cwd=ROOT, capture_output=True, timeout=15)
        self.assertEqual(result.returncode, code, result.stderr)
        self.assertNotIn(b"Traceback", result.stderr)
        if result.stderr:
            self.assertEqual(code, 2)
            self.assertFalse(result.stdout)
        return result

    def test_repeated_measured_payload_quarantines_both_copies_and_keeps_reason(self):
        raw = json.loads((DATA / "fresh-bound-study.json").read_bytes())
        before, after = raw["runs"][:2]
        after["requests"] = [dict(row, id=f"copy-{i}") for i, row in enumerate(reversed(before["requests"]))]
        path = self.save("clone.json", raw)
        args = ["--gate-system", "fresh-gpu", "--gate-rate-mrps", "4000"]
        for extra in ([], ["--block-reliability-bps", "9000", "--assume-independent-repeats"]):
            report = json.loads(self.cli(path, *args, *extra, code=2).stdout)
            self.assertEqual(report["gate"]["status"], "incomplete")
            self.assertEqual(report["gate"]["blocker"]["block_gaps"],
                             {r["block"]: ["reused_capture_payload"] for r in (before, after)})
            point = report["systems"]["fresh-gpu"]["points"][0]
            self.assertIsNone(point["worst_pass_bps_floor"])
            if extra:
                self.assertIsNone(point["reliability"]["n"])
        self.assertIn(b"reused_capture_payload", self.cli(path, *args, "--format", "markdown", code=2).stdout)
        first = analyze(raw)
        raw["runs"].reverse()
        self.assertEqual(first, analyze(raw))

    def test_cross_arm_copy_is_not_a_measurement_or_a_sign(self):
        raw = v2()
        raw["design"]["evidence"] = "measured"
        before = raw["runs"][0]
        other = next(run for run in raw["runs"] if run["system"] != before["system"])
        other["requests"] = deepcopy(before["requests"])
        report = analyze(raw)
        for system in ("steady", "edge"):
            self.assertEqual(gate(report, system, 1000, False), ("incomplete", 2))
        pair = contrast(report, "edge", "steady", True)["points"][0]
        self.assertIsNone(pair["bonferroni_sign_p"])
        self.assertEqual(pair["gaps"][0]["reason"], "reused_capture_payload")
        self.assertEqual(compare(report, "steady", "edge")["rows"][0]["reason"], "reused_capture_payload")

    def test_compact_decision_preserves_gate_provenance_and_only_requested_prefix(self):
        args = ["--plan", DATA / "fresh-bound-plan.json",
                "--environment", DATA / "fresh-bound-environment.json",
                "--gate-system", "fresh-gpu", "--gate-rate-mrps", 4000]
        path = DATA / "fresh-bound-study.json"
        full = json.loads(self.cli(path, *args).stdout)
        small = json.loads(self.cli(path, *args, "--format", "decision").stdout)
        for key in ("study_sha256", "plan_sha256", "environment_binding",
                    "environment_file_sha256", "gate", "arrival_evidence"):
            self.assertEqual(small[key], full[key])
        self.assertNotIn("systems", small)
        grid = full["systems"]["fresh-gpu"]["points"]
        self.assertEqual([p["rate_mrps"] for p in small["points"]],
                         [p["rate_mrps"] for p in grid if p["rate_mrps"] <= 4000])
        self.assertTrue(all("blocks" not in p for p in small["points"]))

    def test_csv_keeps_every_point_and_marks_only_the_requested_gate(self):
        path = self.save("grid.json", v2())
        options = ["--allow-synthetic-gate", "--gate-system", "edge", "--gate-rate-mrps", 4000]
        report = json.loads(self.cli(path, *options, code=1).stdout)
        raw = self.cli(path, *options, "--format", "csv", code=1).stdout
        self.assertNotIn(b"\r\r\n", raw)
        rows = list(csv.DictReader(io.StringIO(raw.decode("utf-8"), newline="")))
        points = [(key, p) for key, s in report["systems"].items() for p in s["points"]]
        self.assertEqual(len(rows), len(points))
        for row, (system, point) in zip(rows, points):
            self.assertEqual(row["study_sha256"], report["study_sha256"])
            self.assertEqual(row["system"], system)
            self.assertEqual(int(row["rate_mrps"]), point["rate_mrps"])
            self.assertEqual(row["status"], point["status"])
            self.assertEqual(row["reliability_status"], "")
            self.assertEqual(row["n"], "")
        gate, = [row for row in rows if row["gate_status"]]
        self.assertEqual((gate["system"], gate["rate_mrps"], gate["gate_status"]), ("edge", "4000", "fail"))
        self.assertEqual(gate["blocker_rate_mrps"], "2000")

    def test_csv_distinguishes_reliability_from_observed_pass(self):
        path = self.save("grid.json", v2())
        options = ["--allow-synthetic-gate", "--gate-system", "edge", "--gate-rate-mrps", 1000,
                   "--block-reliability-bps", 9000, "--assume-independent-repeats"]
        raw = self.cli(path, *options, "--format", "csv", code=2).stdout
        rows = csv.DictReader(io.StringIO(raw.decode("utf-8"), newline=""))
        row, = [r for r in rows if r["gate_status"]]
        self.assertEqual(row["reliability_status"], "inconclusive")
        self.assertEqual(row["blocker_layer"], "reliability")
        self.assertEqual(row["in_observed_pass_prefix"], "1")
        self.assertGreater(int(row["n"]), 0)
        self.assertLess(int(row["lower_bps"]), int(row["reliability_target_bps"]))

    def test_compact_gate_keeps_failure_and_uncertainty_distinct(self):
        path = self.save("grid.json", v2())
        args = ["--gate-system", "edge", "--format", "decision", "--gate-rate-mrps"]
        refused = self.cli(path, *args, 1000, code=2)
        self.assertEqual(json.loads(refused.stdout)["gate"]["status"], "synthetic_evidence")
        args.insert(0, "--allow-synthetic-gate")
        failed = json.loads(self.cli(path, *args, 4000, code=1).stdout)
        self.assertEqual(failed["gate"]["blocker"]["rate_mrps"], 2000)
        uncertain = json.loads(self.cli(path, *args, 1000, "--block-reliability-bps", 9000,
                                       "--assume-independent-repeats", code=2).stdout)
        self.assertEqual(uncertain["gate"]["blocker"]["layer"], "reliability")
        self.assertEqual(uncertain["reliability"]["target_bps"], 9000)
        self.assertEqual(len(uncertain["points"]), 1)
        self.assertEqual(uncertain["points"][0]["reliability"]["status"], "inconclusive")

    def test_compact_decision_lists_all_gaps_through_target_in_rate_order(self):
        raw = v2()
        raw["runs"] = [r for r in raw["runs"] if not (
            r["system"] == "edge" and r["block"] == "repeat-c")]
        late = next(r for r in raw["runs"] if
                    (r["system"], r["rate_mrps"], r["block"]) == ("edge", 2000, "repeat-b"))
        late["requests"][0]["dispatch_offset_ms"] = 150
        raw["runs"].reverse()
        args = ["--gate-system", "edge", "--allow-synthetic-gate", "--gate-rate-mrps", 2000]
        path = self.save("gaps.json", raw)
        decision = json.loads(self.cli(path, *args, "--format", "decision", code=2).stdout)
        full = json.loads(self.cli(path, *args, code=2).stdout)
        self.assertEqual(decision["gate"], full["gate"])
        self.assertEqual(decision["gate"]["blocker"]["rate_mrps"], 1000)
        points = decision["points"]
        self.assertEqual([p["rate_mrps"] for p in points], [1000, 2000])
        self.assertEqual([p["missing_blocks"] for p in points], [["repeat-c"], ["repeat-c"]])
        self.assertEqual(points[0]["block_gaps"], {})
        self.assertIn("missing_or_late_dispatch", points[1]["block_gaps"]["repeat-b"])
        self.assertNotIn("blocks", points[1])

    def test_decision_requires_a_gate_before_loading_data(self):
        result = self.cli(self.folder / "absent.json", "--format", "decision", code=2)
        self.assertIn(b"decision format requires", result.stderr)

    def test_gate_locates_lower_blocking_point_and_missing_repeat(self):
        path = self.save("grid.json", v2())
        args = ["--allow-synthetic-gate", "--gate-rate-mrps", "4000", "--gate-system"]
        failed = json.loads(self.cli(path, *args, "edge", code=1).stdout)
        self.assertEqual(failed["gate"]["blocker"], dict(layer="observed", rate_mrps=2000,
                                                        limiting_block="repeat-b", worst_pass_bps_floor=8400))
        detail = self.cli(path, *args, "edge", "--format", "markdown", code=1).stdout
        self.assertIn(b"| `long` | 8000 | 16 / 20 | 4 |", detail)
        self.assertIn(b"Miss counts can overlap", detail)
        gap = json.loads(self.cli(path, *args, "steady", code=2).stdout)
        self.assertEqual(gap["gate"]["blocker"]["missing_blocks"], ["repeat-c"])
        result = self.cli(path, "--allow-synthetic-gate", "--gate-rate-mrps", 1000, "--gate-system", "edge",
                          "--block-reliability-bps", 9000, "--assume-independent-repeats", code=2)
        self.assertEqual(json.loads(result.stdout)["gate"]["blocker"]["layer"], "reliability")

    def test_incomplete_prefix_keeps_priority_but_observed_failure_remains_visible(self):
        raw = v2()
        raw["runs"] = [r for r in raw["runs"] if
                       (r["system"], r["rate_mrps"], r["block"]) != ("edge", 4000, "repeat-c")]
        out = self.cli(self.save("gap.json", raw), "--gate-system", "edge", "--gate-rate-mrps", 4000,
                       "--allow-synthetic-gate", code=2)
        report = json.loads(out.stdout)
        self.assertEqual(report["gate"]["blocker"]["rate_mrps"], 4000)
        self.assertEqual(report["systems"]["edge"]["points"][1]["status"], "fail")

    def test_external_plan_is_checked_by_all_analysis_commands(self):
        for module, filename, args in (
            ("load_envelope", "fresh-study.json", []),
            ("load_envelope.paired", "slots-study.json", ["--baseline", "slot-1", "--treatment", "slot-2"]),
            ("load_envelope.mix_validate", "mix-study.json", ["--reference", "long20", "--validation", "long80"]),
        ):
            path = DATA / filename
            raw = json.loads(path.read_bytes())
            plan = {"schema_version": raw["schema_version"], "design": raw["design"]}
            trusted = self.save("trusted.json", plan)
            result = self.cli(path, *args, "--plan", trusted, module=module)
            self.assertEqual(json.loads(result.stdout)["plan_sha256"], hashlib.sha256(trusted.read_bytes()).hexdigest())
            raw["design"]["target_pass_bps"] -= 1
            bad = self.cli(self.save("weaker.json", raw), *args, "--plan", trusted, module=module, code=2)
            self.assertIn(b"does not match supplied plan", bad.stderr)

    def test_plan_preserves_types_and_declared_array_order(self):
        path = DATA / "fresh-study.json"
        plan = json.loads(path.read_bytes())
        plan.pop("runs")
        for mutation in ("type", "order"):
            changed = deepcopy(plan)
            if mutation == "type":
                changed["schema_version"] = 2.0
            else:
                changed["design"]["blocks"].reverse()
            self.assertIn(b"does not match supplied plan", self.cli(
                path, "--plan", self.save("plan.json", changed), code=2).stderr)

    def test_archived_environment_is_identified_as_partial_and_mismatch_fails_closed(self):
        path = DATA / "fresh-bound-study.json"
        env = DATA / "fresh-bound-environment.json"
        result = json.loads(self.cli(path, "--environment", env, "--plan", DATA / "fresh-bound-plan.json").stdout)
        self.assertEqual(result["plan_sha256"], "4c9458049caf48cfa7eb0635975e615ba7e5ebdfa64cc642e75fbb086b32fbcf")
        self.assertEqual(result["environment_binding"], "environment_only")
        self.assertEqual(result["environment_file_sha256"], hashlib.sha256(env.read_bytes()).hexdigest())
        wrong = json.loads(env.read_bytes())
        wrong["device"] += "-changed"
        self.assertIn(b"digest mismatch", self.cli(
            path, "--environment", self.save("wrong.json", wrong), code=2).stderr)
        self.assertIn(b"does not match study protocol", self.cli(
            DATA / "fresh-study.json", "--environment", env, code=2).stderr)

    def test_bound_design_rejects_slo_changes_even_if_protocol_label_is_unchanged(self):
        raw = v2()
        raw["design"]["evidence"] = "measured"
        sidecar = bind_environment(raw, "Vulkan0", {"slots": 2})
        self.assertEqual(verify_environment(raw, sidecar), "environment_and_design")
        raw["design"]["strata"]["short"]["max_ttft_ms"] += 1
        with self.assertRaisesRegex(EvidenceError, "design mismatch"):
            verify_environment(raw, sidecar)

    def test_ambiguous_or_ignored_flags_never_authorize_gate(self):
        path = DATA / "fresh-bound-study.json"
        self.assertIn(b"unrecognized arguments", self.cli(path, "--env", "x", code=2).stderr)
        self.assertIn(b"require block reliability mode", self.cli(path, "--family-alpha-bps", 500, code=2).stderr)

    def test_paired_replication_has_same_offers_but_does_not_certify_reliability(self):
        path = DATA / "slots-bound-study.json"
        audit = ["--plan", DATA / "slots-bound-plan.json", "--environment", DATA / "slots-bound-environment.json"]
        gate_args = [*audit, "--gate-system", "slot-2", "--gate-rate-mrps", 8000]
        report = json.loads(self.cli(path, *gate_args).stdout)
        self.assertEqual(report["environment_binding"], "environment_and_design")
        self.assertEqual(report["study_sha256"], "de225b9da659c8b413c7b9ae1b59a87af3355836035a219377eecbe5e24de10d")
        self.assertEqual(report["plan_sha256"], "6ab4566175d3ec39cadbc5e362efaf861278fc02176abd0ac14b5e1c908f6a54")
        self.assertEqual(report["environment_file_sha256"], "542e99928315b744604f007fd3009e902c50df6d4d0978d86a2ebf1c0445c5a8")
        self.assertEqual(report["gate"]["status"], "pass")
        old = analyze(json.loads((DATA / "slots-study.json").read_bytes()))
        for arm in ("slot-1", "slot-2"):
            now = report["systems"][arm]["points"][0]["blocks"]
            then = old["systems"][arm]["points"][0]["blocks"]
            self.assertEqual([b["offered_schedule_fingerprint"] for b in now],
                             [b["offered_schedule_fingerprint"] for b in then])
        paired = json.loads(self.cli(path, *audit, "--baseline", "slot-1", "--treatment", "slot-2",
                                     module="load_envelope.paired").stdout)
        self.assertEqual(paired["points"][0]["median_delta_bps_floor"], 5312)
        checked = json.loads(self.cli(path, *gate_args, "--block-reliability-bps", 9000,
                                      "--assume-independent-repeats", code=2).stdout)
        self.assertEqual(checked["gate"]["status"], "inconclusive")
        self.assertEqual(checked["gate"]["blocker"]["lower_bps"], 5782)
