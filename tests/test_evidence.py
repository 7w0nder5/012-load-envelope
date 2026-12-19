from fractions import Fraction
import gzip
import hashlib
from io import BytesIO
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from evidence_fixture import v2
from examples.demo import study
from examples.measure_independent import bind_environment, plan as fresh_plan
from examples.public_vllm import decode
from load_envelope.__main__ import gate
from load_envelope.artifacts import write_new_json
from load_envelope.assemble import assemble
from load_envelope.llama_lab import stream_result
from load_envelope.mix_validate import compare
from load_envelope.paired import contrast, sign_p_value
from load_envelope.study import EvidenceError, analyze

ROOT = Path(__file__).resolve().parents[1]


class MemorySSE(BytesIO):
    status = 200

    def getheader(self, key, default):
        return "text/event-stream" if key == "Content-Type" else default


class EvidenceTests(unittest.TestCase):
    def test_dispatch_failure_is_not_a_server_arrival(self):
        raw = v2()
        raw["runs"][0]["requests"][0].update(status="error", ttft_ms=None, e2e_ms=None,
                                             output_tokens=None, dispatch_offset_ms=None)
        row = analyze(raw)["systems"]["edge"]["points"][0]["blocks"][0]
        self.assertEqual(row["actual_rate_mrps_floor"], 975)
        self.assertEqual(row["gaps"], ["arrival_rate_outside_tolerance", "missing_or_late_dispatch"])

    def test_late_dispatch_and_capture_id_reuse(self):
        raw = v2()
        r = raw["runs"][0]["requests"][0]
        r["dispatch_offset_ms"] = r["arrival_offset_ms"] + 101
        first = analyze(raw)["systems"]["edge"]["points"][0]["blocks"][0]
        self.assertEqual(first["gaps"], ["missing_or_late_dispatch"])
        raw["runs"][1]["capture_id"] = raw["runs"][0]["capture_id"]
        with self.assertRaisesRegex(EvidenceError, "capture_id reused"):
            analyze(raw)

    def test_dispatch_window_is_half_open_and_lag_limit_inclusive(self):
        raw = v2()
        first = raw["runs"][0]
        point = lambda: analyze(raw)["systems"]["edge"]["points"][0]["blocks"][0]
        row = first["requests"][0]
        row["dispatch_offset_ms"] = 100
        self.assertEqual(point()["gaps"], [])
        last = first["requests"][-1]
        last.update(arrival_offset_ms=first["window_ms"] - 1, dispatch_offset_ms=first["window_ms"])
        self.assertEqual(point()["missing_or_late_dispatches"], 1)
        last["arrival_offset_ms"] = first["window_ms"]
        with self.assertRaisesRegex(EvidenceError, "arrival_offset_ms"):
            point()

    def test_measured_gate_uses_dispatch_evidence_by_default(self):
        raw = study()
        raw["design"]["evidence"] = "measured"
        report = analyze(raw)
        self.assertEqual(gate(report, "steady", 2000, False), ("dispatch_evidence_required", 2))
        self.assertEqual(gate(report, "steady", 2000, False, True), ("pass", 0))

    def test_assemble_canonicalizes_and_will_not_overwrite(self):
        raw = v2()
        plan = {k: v for k, v in raw.items() if k != "runs"}
        self.assertEqual(assemble(plan, raw["runs"]), assemble(plan, list(reversed(raw["runs"]))))
        with TemporaryDirectory() as temp:
            directory = Path(temp)
            paths = [directory / f"run{i}.json" for i in range(2)]
            for p, run in zip(paths, raw["runs"]):
                p.write_text(json.dumps(run), encoding="ascii")
            (directory / "plan.json").write_text(json.dumps(plan), encoding="ascii")
            output = directory / "study.json"
            cmd = [sys.executable, "-B", "-m", "load_envelope.assemble", "--plan", str(directory / "plan.json"),
                   "--output", str(output), *(str(p) for p in paths)]
            self.assertEqual(subprocess.run(cmd, cwd=ROOT, capture_output=True, timeout=10).returncode, 0)
            first = output.read_bytes()
            self.assertEqual(subprocess.run(cmd, cwd=ROOT, capture_output=True, timeout=10).returncode, 2)
            self.assertEqual(output.read_bytes(), first)

    def test_atomic_publish_error_leaves_no_partial_target(self):
        with TemporaryDirectory() as temp:
            directory = Path(temp)
            output = directory / "study.json"
            with patch("load_envelope.artifacts.os.link", side_effect=OSError("simulated failure")):
                with self.assertRaisesRegex(EvidenceError, "cannot publish"):
                    write_new_json(output, {"a": 1})
            self.assertEqual(list(directory.iterdir()), [])

    def test_public_adapter_half_open_window_and_failed_denominator(self):
        rows = [dict(request_id=f"r-{i}", offered_at_s=t, ttft_s=0.123456, e2e_s=1.234,
                     outcome="error" if i == 2 else "ok", output_tokens=10, input_tokens=108)
                for i, t in enumerate((59.9, 60, 299.999, 300))]
        compressed = gzip.compress("\n".join(map(json.dumps, rows)).encode("utf-8"))
        result = decode(compressed, hashlib.sha256(compressed).hexdigest())
        self.assertEqual([r["id"] for r in result], ["r-1", "r-2"])
        self.assertEqual((result[0]["ttft_ms"], result[1]["status"], result[1]["e2e_ms"]), (124, "error", None))
        with self.assertRaisesRegex(EvidenceError, "pinned digest"):
            decode(compressed, "0" * 64)
        rows[2]["input_tokens"] = 999
        changed = gzip.compress("\n".join(map(json.dumps, rows)).encode("utf-8"))
        with self.assertRaisesRegex(EvidenceError, "failed source row"):
            decode(changed, hashlib.sha256(changed).hexdigest())

    def test_native_stream_requires_terminal_token_accounting(self):
        def event(**fields):
            return ("data: " + json.dumps(fields) + "\n\n").encode("ascii")
        start = event(stop=False, tokens=[123, 124], content="ignored")
        end = event(stop=True, tokens=[], tokens_predicted=2, truncated=False)
        with patch("load_envelope.llama_lab.monotonic_ns", side_effect=(1_001_001, 1_002_000, 3_000_000)):
            self.assertEqual(stream_result(MemorySSE(start + end), 0, 2, 1), (2, 3, 2))
        with self.assertRaises(EvidenceError):
            stream_result(MemorySSE(start), 0, 2, 10)

    def test_mix_validation_uses_observed_holdout_and_preserves_missing_pairs(self):
        raw = v2()
        result = compare(analyze(raw), "steady", "edge")
        self.assertEqual(result["evaluated_pairs"], 8)
        self.assertEqual(result["planned_pairs"], 9)
        target = next(row for row in result["rows"] if row["rate_mrps"] == 2000 and row["block"] == "repeat-b")
        self.assertEqual((target["projected_pass_bps_floor"], target["observed_pass_bps_floor"]), (10000, 9000))
        with self.assertRaisesRegex(EvidenceError, "two different"):
            compare(analyze(raw), "steady", "steady")

    def test_mix_validation_requires_matching_schedule_and_cli_reports_overoptimism(self):
        actual = ROOT / "data" / "local" / "mix-study.json"
        cmd = [sys.executable, "-B", "-m", "load_envelope.mix_validate", str(actual),
               "--reference", "long20", "--validation", "long80"]
        first = subprocess.run(cmd, cwd=ROOT, capture_output=True, timeout=10)
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertEqual(json.loads(first.stdout)["evaluated_pairs"], 12)
        gated = subprocess.run(cmd + ["--max-optimism-bps", "200"], cwd=ROOT, capture_output=True, timeout=10)
        self.assertEqual(gated.returncode, 1, gated.stderr)
        self.assertEqual(json.loads(gated.stdout)["excess_optimism_pairs"], 2)
        raw = v2()
        raw["runs"][0]["requests"][1]["arrival_offset_ms"] -= 1
        result = compare(analyze(raw), "steady", "edge")
        self.assertEqual(result["rows"][0]["reason"], "arrival_schedule_mismatch")

    def test_fresh_environment_digest_changes_when_device_or_flags_change(self):
        one, two = fresh_plan(), fresh_plan()
        a = bind_environment(one, "Vulkan0", {"slots": 2})
        b = bind_environment(two, "Vulkan1", {"slots": 2})
        self.assertNotEqual(a["environment_sha256"], b["environment_sha256"])
        self.assertEqual(one["design"]["protocol"], a["protocol"])
        self.assertEqual(a, bind_environment(fresh_plan(), "Vulkan0", {"slots": 2}))

    def test_paired_sign_test_and_missing_pair(self):
        self.assertEqual(sign_p_value(8, 0), Fraction(1, 128))
        self.assertEqual(sign_p_value(0, 0), 1)
        report = contrast(analyze(v2()), "edge", "steady", True)
        mid = report["points"][1]
        self.assertEqual((mid["wins"], mid["losses"], mid["ties"]), (1, 0, 2))
        self.assertEqual(mid["bonferroni_sign_p"], {"denominator": 1, "numerator": 1})
        self.assertIsNone(report["points"][2]["bonferroni_sign_p"])
        self.assertEqual(report["points"][2]["gaps"], [{"block": "repeat-c", "reason": "missing_or_ineligible_capture"}])

    def test_paired_clone_cannot_manufacture_independent_wins(self):
        raw = v2()
        raw["runs"][1]["requests"] = list(raw["runs"][0]["requests"])
        result = contrast(analyze(raw), "edge", "steady", True)["points"][0]
        self.assertEqual(len(result["gaps"]), 2)
        self.assertEqual({r["reason"] for r in result["gaps"]}, {"reused_capture_payload"})
        self.assertIsNone(result["bonferroni_sign_p"])

    def test_paired_requires_classes_matched_at_each_arrival(self):
        raw = v2()
        requests = raw["runs"][0]["requests"]
        first = requests[0]
        other = next(row for row in requests if row["stratum"] != first["stratum"])
        first["arrival_offset_ms"], other["arrival_offset_ms"] = other["arrival_offset_ms"], first["arrival_offset_ms"]
        first["dispatch_offset_ms"], other["dispatch_offset_ms"] = other["dispatch_offset_ms"], first["dispatch_offset_ms"]
        point = contrast(analyze(raw), "edge", "steady", True)["points"][0]
        self.assertIn("unmatched_offered_schedule", {gap["reason"] for gap in point["gaps"]})
        self.assertIsNone(point["bonferroni_sign_p"])

    def test_measured_slot_artifact_separates_improvement_from_gate_pass(self):
        from load_envelope.artifacts import read_study

        raw, digest = read_study(ROOT / "data" / "local" / "slots-study.json")
        self.assertEqual(digest, "bc575477e3ef2d7a7cd311f262fe8dee045488fa0545681635b186bc8e26be5c")
        report = analyze(raw)
        point = contrast(report, "slot-1", "slot-2", True)["points"][0]
        self.assertEqual((point["wins"], point["losses"], point["ties"]), (8, 0, 0))
        self.assertEqual(point["median_delta_bps_floor"], 5500)
        self.assertEqual(point["bonferroni_sign_p"], {"numerator": 1, "denominator": 128})
        self.assertEqual(gate(report, "slot-2", 8000, False), ("fail", 1))

    def test_measured_repeat_artifact_reproduces_statistical_gate(self):
        from load_envelope.artifacts import read_study
        from load_envelope.reliability import analyze_reliability

        raw, digest = read_study(ROOT / "data" / "local" / "fresh-study.json")
        self.assertEqual(digest, "0bc2f865cbb3837426bebc646058cbbdb5ada71448c12447c093410c4875ef85")
        report = analyze_reliability(analyze(raw), 9000, 500, assume_independent=True)
        point = report["systems"]["fresh-gpu"]["points"][0]["reliability"]
        self.assertEqual((point["n"], point["passes"], point["lower_bps"], point["upper_bps"]),
                         (40, 40, 9119, 10_000))
        self.assertEqual(gate(report, "fresh-gpu", 4000, False), ("pass", 0))

    def test_replication_sidecar_binds_plan_and_reproduces_gate(self):
        from load_envelope.artifacts import read_study
        from load_envelope.reliability import analyze_reliability

        data = ROOT / "data" / "local"
        raw, digest = read_study(data / "fresh-bound-study.json")
        sidecar, sidecar_digest = read_study(data / "fresh-bound-environment.json")
        self.assertEqual(digest, "4c27718290a0d54f5ad4fd82ff4923ce2ea75715a9cfcaa84c0eab99efe72a77")
        self.assertEqual(sidecar_digest, "a0ecccb35b43814b336cd1d90bac3c4cf57a4325e61664ab69229424f09bdfb0")
        protocol = sidecar.pop("protocol")
        digest = sidecar.pop("environment_sha256")
        encoded = json.dumps(sidecar, sort_keys=True, separators=(",", ":")).encode("ascii")
        self.assertEqual(hashlib.sha256(encoded).hexdigest(), digest)
        self.assertEqual(raw["design"]["protocol"], "env-" + digest)
        self.assertEqual(protocol, raw["design"]["protocol"])
        report = analyze_reliability(analyze(raw), 9000, 500, assume_independent=True)
        point = report["systems"]["fresh-gpu"]["points"][0]
        self.assertEqual(point["reliability"]["passes"], 40)
        self.assertEqual(point["worst_pass_bps_floor"], 10000)
        self.assertEqual(sum(b["dispatch_in_window"] for b in point["blocks"]), 1600)
        self.assertEqual(sum(s["errors"] for b in point["blocks"] for s in b["strata"].values()), 0)
        original = analyze(read_study(data / "fresh-study.json")[0])["systems"]["fresh-gpu"]["points"][0]
        self.assertEqual(len({b["capture_fingerprint"] for b in original["blocks"] + point["blocks"]}), 80)
        self.assertEqual([b["offered_schedule_fingerprint"] for b in point["blocks"]],
                         [b["offered_schedule_fingerprint"] for b in original["blocks"]])
        self.assertEqual(max(b["dispatch_lag_ms"]["max"] for b in point["blocks"]), 34)
        self.assertEqual(gate(report, "fresh-gpu", 4000, False), ("pass", 0))
