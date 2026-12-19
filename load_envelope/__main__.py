import argparse
import json
from pathlib import Path
import sys

from .study import EvidenceError, analyze, require
from .reliability import analyze_reliability
from .artifacts import read_study


def gate(report, system, rate, allow_synthetic, allow_legacy=False):
    require(system in report["systems"], "unknown gate system")
    points = report["systems"][system]["points"]
    require(any(p["rate_mrps"] == rate for p in points), "gate rate is not in planned grid")
    prefix = [p for p in points if p["rate_mrps"] <= rate]
    if report["evidence"] == "synthetic" and not allow_synthetic:
        return "synthetic_evidence", 2
    if (report["evidence"] == "measured" and not allow_legacy
            and report["arrival_evidence"] != "client_dispatch_offsets"):
        return "dispatch_evidence_required", 2
    if any(p["status"] == "incomplete" for p in prefix):
        return "incomplete", 2
    if not prefix[-1]["in_observed_pass_prefix"]:
        return "fail", 1
    if "reliability" in report:
        states = {p["reliability"]["status"] for p in prefix}
        if "fail" in states:
            return "fail", 1
        if "inconclusive" in states:
            return "inconclusive", 2
        return "pass", 0
    return "pass", 0


def markdown(report):
    lines = ["# Inference capacity evidence", "",
             f"- Evidence: **{report['evidence']}**",
             f"- Model / workload: `{report['model']}` / `{report['workload']}`",
             f"- Protocol: `{report['protocol']}`",
             f"- Arrival evidence: `{report['arrival_evidence']}`",
             f"- Joint pass target: `{report['target_pass_bps']}` bps",
             f"- Study SHA-256: `{report['study_sha256']}`", "",
             "| System | Target RPS | Reweighted worst pass (bps, floor) | Point | Within observed pass prefix |",
             "| --- | ---: | ---: | --- | --- |"]
    for system, result in report["systems"].items():
        for point in result["points"]:
            worst = point["worst_pass_bps_floor"]
            rate = point["rate_mrps"]
            lines.append(f"| `{system}` | {rate // 1000}.{rate % 1000:03d} | "
                         f"{worst if worst is not None else '—'} | {point['status']} | "
                         f"{'yes' if point['in_observed_pass_prefix'] else 'no'} |")
    lines.extend(("", "## Stratum policy", "",
                  "| Stratum | Share interval (bps) | Max TTFT / E2E / TPOT (ms) | Min output tokens |",
                  "| --- | ---: | ---: | ---: |"))
    for key, s in sorted(report["design"]["strata"].items()):
        lines.append(f"| `{key}` | {s['min_share_bps']}–{s['max_share_bps']} | "
                     f"{s['max_ttft_ms']} / {s['max_e2e_ms']} / {s['max_tpot_ms']} | {s['min_output_tokens']} |")
    if "reliability" in report:
        reliability = report["reliability"]
        lines.extend(("", "## Independent-run reliability", "",
                      "Bounds apply to repeats of the declared experiment, not individual requests. "
                      "Independent, identically distributed repeats are caller-assumed, not verified.", "",
                      f"Method: `{reliability['method']}`; family alpha `{reliability['family_alpha_bps']}` bps; "
                      f"planned cells `{reliability['planned_cells']}`; reliability target `{reliability['target_bps']}` bps.", "",
                      "| System | Rate (mRPS) | Passes / runs | Simultaneous bounds (bps) | Point |",
                      "| --- | ---: | ---: | ---: | --- |"))
        for system, result in report["systems"].items():
            for point in result["points"]:
                row = point["reliability"]
                counts = "—" if row["n"] is None else f"{row['passes']} / {row['n']}"
                bounds = "—" if row["n"] is None else f"{row['lower_bps']}–{row['upper_bps']}"
                lines.append(f"| `{system}` | {point['rate_mrps']} | {counts} | {bounds} | {row['status']} |")
    if "gate" in report:
        lines.extend(("", f"Gate: **{report['gate']['status']}**."))
    lines.extend(("", "Mix bounds are conditional reweightings, not reruns at alternative traffic shares. "
                  "Only planned grid points are evaluated; this is not a production guarantee."))
    return "\n".join(lines) + "\n"


def main(argv=None):
    parser = argparse.ArgumentParser(prog="load-envelope")
    parser.add_argument("study", type=Path)
    parser.add_argument("--format", choices=("json", "markdown"), default="json")
    parser.add_argument("--gate-system")
    parser.add_argument("--gate-rate-mrps", type=int)
    parser.add_argument("--allow-synthetic-gate", action="store_true")
    parser.add_argument("--allow-legacy-scheduled-only", action="store_true",
                        help="explicitly allow a measured v1 gate without dispatch evidence")
    parser.add_argument("--block-reliability-bps", type=int,
                        help="enable simultaneous reliability inference for independent repeated runs")
    parser.add_argument("--family-alpha-bps", type=int, default=500)
    parser.add_argument("--assume-independent-repeats", action="store_true")
    args = parser.parse_args(argv)
    try:
        require((args.gate_system is None) == (args.gate_rate_mrps is None),
                "specify both gate system and rate")
        require(not (args.allow_synthetic_gate or args.allow_legacy_scheduled_only) or args.gate_system is not None,
                "gate options require a gate")
        raw, digest = read_study(args.study)
        report = analyze(raw)
        if args.block_reliability_bps is not None:
            analyze_reliability(report, args.block_reliability_bps, args.family_alpha_bps,
                                assume_independent=args.assume_independent_repeats)
        else:
            require(args.family_alpha_bps == 500 and not args.assume_independent_repeats,
                    "inference options require block reliability mode")
        report["study_sha256"] = digest
        code = 0
        if args.gate_system is not None:
            status, code = gate(report, args.gate_system, args.gate_rate_mrps,
                                args.allow_synthetic_gate, args.allow_legacy_scheduled_only)
            report["gate"] = {"system": args.gate_system, "rate_mrps": args.gate_rate_mrps, "status": status,
                              "criterion": "observed_prefix_and_independent_run_reliability"
                              if "reliability" in report else "observed_prefix"}
        output = (markdown(report) if args.format == "markdown"
                  else json.dumps(report, sort_keys=True, indent=2, ensure_ascii=True) + "\n")
    except EvidenceError as exc:
        print(f"load-envelope: {exc}", file=sys.stderr)
        return 2
    sys.stdout.buffer.write(output.encode("utf-8"))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
