"""Check traffic-mix reweighting against a separately captured workload arm."""

import argparse
from fractions import Fraction
import json
from pathlib import Path
import sys

from .artifacts import read_study
from .study import BPS, EvidenceError, analyze, floor, integer, require, reused_capture_fingerprints


def compare(report, reference, validation, max_optimism_bps=None):
    require(report["schema_version"] == 2, "mix validation needs attributable schema v2 captures")
    systems = report["systems"]
    require(reference != validation and reference in systems and validation in systems,
            "specify two different systems from the study")
    threshold = report["target_pass_bps"]
    if max_optimism_bps is not None:
        integer(max_optimism_bps, 0, BPS, "max optimism")
    reused = reused_capture_fingerprints((systems[reference], systems[validation]))
    results = []
    for before, after in zip(systems[reference]["points"], systems[validation]["points"]):
        rate = before["rate_mrps"]
        before_by_block = {b["block"]: b for b in before["blocks"]}
        after_by_block = {b["block"]: b for b in after["blocks"]}
        for block in report["design"]["blocks"]:
            old, new = before_by_block.get(block), after_by_block.get(block)
            result = {"rate_mrps": rate, "block": block}
            if old is None or new is None or old["gaps"] or new["gaps"]:
                results.append({**result, "status": "incomplete", "reason": "missing_or_ineligible_capture"})
                continue
            if old["capture_fingerprint"] in reused or new["capture_fingerprint"] in reused:
                results.append({**result, "status": "incomplete", "reason": "reused_capture_payload"})
                continue
            if old["arrival_schedule_fingerprint"] != new["arrival_schedule_fingerprint"]:
                results.append({**result, "status": "incomplete", "reason": "arrival_schedule_mismatch"})
                continue
            n_new = sum(row["attempts"] for row in new["strata"].values())
            n_old = sum(row["attempts"] for row in old["strata"].values())
            shares = {key: Fraction(BPS * row["attempts"], n_new) for key, row in new["strata"].items()}
            if any(not report["design"]["strata"][key]["min_share_bps"] <= share <=
                       report["design"]["strata"][key]["max_share_bps"] for key, share in shares.items()):
                results.append({**result, "status": "incomplete", "reason": "validation_mix_outside_bounds"})
                continue
            projected = sum(share * Fraction(old["strata"][key]["compliant"], old["strata"][key]["attempts"])
                            for key, share in shares.items())
            realized = Fraction(sum(row["compliant"] for row in new["strata"].values()) * BPS, n_new)
            total_variation = sum(abs(share - Fraction(BPS * old["strata"][key]["attempts"], n_old))
                                  for key, share in shares.items()) / 2
            shifts = {key: floor(BPS * (Fraction(counts["compliant"], counts["attempts"])
                                        - Fraction(old["strata"][key]["compliant"],
                                                   old["strata"][key]["attempts"])))
                      for key, counts in new["strata"].items()}
            results.append({**result, "status": "evaluated", "projected_pass_bps_floor": floor(projected),
                            "observed_pass_bps_floor": floor(realized),
                            "projection_error_bps_floor": floor(projected - realized),
                            "projected_pass": projected >= threshold, "observed_pass": realized >= threshold,
                            "mix_total_variation_bps_floor": floor(total_variation),
                            "class_conditionals_change_bps_floor": shifts,
                            "excess_optimism": max_optimism_bps is not None and projected - realized > max_optimism_bps,
                            "validation_mix_bps_floor": {key: floor(share) for key, share in shares.items()}})
    measured = [r for r in results if r["status"] == "evaluated"]
    return {"schema_version": 1, "evidence": report["evidence"], "reference": reference,
            "validation": validation, "target_pass_bps": threshold,
            "max_optimism_bps": max_optimism_bps,
            "evaluated_pairs": len(measured), "planned_pairs": len(results),
            "false_passes": sum(r["projected_pass"] and not r["observed_pass"] for r in measured),
            "false_fails": sum(not r["projected_pass"] and r["observed_pass"] for r in measured),
            "excess_optimism_pairs": sum(r["excess_optimism"] for r in measured),
            "rows": results}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("study", type=Path)
    parser.add_argument("--reference", required=True)
    parser.add_argument("--validation", required=True)
    parser.add_argument("--max-optimism-bps", type=int,
                        help="fail if a matched projection overstates observed pass by more than this limit")
    args = parser.parse_args(argv)
    try:
        raw, digest = read_study(args.study)
        result = compare(analyze(raw), args.reference, args.validation, args.max_optimism_bps)
    except EvidenceError as exc:
        print(f"load-envelope mix validation: {exc}", file=sys.stderr)
        return 2
    result["study_sha256"] = digest
    sys.stdout.buffer.write((json.dumps(result, sort_keys=True, indent=2) + "\n").encode("ascii"))
    if result["evaluated_pairs"] != result["planned_pairs"]:
        return 2
    return 1 if result["false_passes"] or result["excess_optimism_pairs"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
