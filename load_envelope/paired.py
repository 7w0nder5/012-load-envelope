"""Paired comparison on identical planned schedules and offered class counts."""

import argparse
from fractions import Fraction
import json
from math import comb
from pathlib import Path
from statistics import median
import sys

from .artifacts import read_study
from .study import BPS, EvidenceError, analyze, floor, require, reused_capture_fingerprints


def sign_p_value(wins, losses):
    n = wins + losses
    return min(Fraction(1), Fraction(2 * sum(comb(n, i) for i in range(min(wins, losses) + 1)), 2**n))


def attainment(block):
    counts = block["strata"].values()
    return Fraction(BPS * sum(r["compliant"] for r in counts), sum(r["attempts"] for r in counts))


def contrast(report, baseline, treatment, independent):
    require(report["schema_version"] == 2, "paired comparison requires schema v2")
    systems = report["systems"]
    require(baseline != treatment and baseline in systems and treatment in systems,
            "specify two different systems from the study")
    reused = reused_capture_fingerprints((systems[baseline], systems[treatment]))
    points = []
    rates = len(systems[baseline]["points"])
    for old, new in zip(systems[baseline]["points"], systems[treatment]["points"]):
        left, right = ({b["block"]: b for b in point["blocks"]} for point in (old, new))
        gaps = []
        pairs = []
        values = []
        for key in report["design"]["blocks"]:
            a, b = left.get(key), right.get(key)
            if a is None or b is None or a["gaps"] or b["gaps"]:
                gaps.append({"block": key, "reason": "missing_or_ineligible_capture"})
            elif a["capture_fingerprint"] in reused or b["capture_fingerprint"] in reused:
                gaps.append({"block": key, "reason": "reused_capture_payload"})
            elif a["offered_schedule_fingerprint"] != b["offered_schedule_fingerprint"]:
                gaps.append({"block": key, "reason": "unmatched_offered_schedule"})
            else:
                av, bv = attainment(a), attainment(b)
                delta = bv - av
                pairs.append({"block": key, "baseline_bps_floor": floor(av), "treatment_bps_floor": floor(bv),
                              "delta_bps_floor": floor(delta)})
                values.append(delta)
        wins, losses = sum(v > 0 for v in values), sum(v < 0 for v in values)
        p = min(Fraction(1), sign_p_value(wins, losses) * rates) if independent and not gaps else None
        points.append({"rate_mrps": old["rate_mrps"], "pairs": pairs, "gaps": gaps,
                       "wins": wins, "losses": losses, "ties": len(values) - wins - losses,
                       "median_delta_bps_floor": floor(median(values)) if values else None,
                       "bonferroni_sign_p": {"numerator": p.numerator, "denominator": p.denominator}
                       if p is not None else None})
    return {"schema_version": 1, "evidence": report["evidence"], "baseline": baseline,
            "treatment": treatment, "metric": "actual_mix_joint_attainment",
            "planned_rates": rates, "independent_signs_assumed_not_verified": independent, "points": points}


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("study", type=Path)
    p.add_argument("--baseline", required=True)
    p.add_argument("--treatment", required=True)
    p.add_argument("--assume-independent-signs", action="store_true",
                   help="show a two-sided sign test under independent fair nonzero signs under the null")
    args = p.parse_args(argv)
    try:
        raw, digest = read_study(args.study)
        report = contrast(analyze(raw), args.baseline, args.treatment, args.assume_independent_signs)
    except EvidenceError as exc:
        print(f"load-envelope paired: {exc}", file=sys.stderr)
        return 2
    report["study_sha256"] = digest
    sys.stdout.buffer.write((json.dumps(report, indent=2, sort_keys=True) + "\n").encode("ascii"))
    return 2 if any(p["gaps"] for p in report["points"]) else 0


if __name__ == "__main__":
    raise SystemExit(main())
