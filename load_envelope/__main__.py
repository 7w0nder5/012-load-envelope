import argparse
import csv
import io
import json
import sys

from .study import EvidenceError, require
from .reliability import analyze_reliability
from .provenance import add_study_arguments, read_report


def _gaps(point):
    return {
        "missing_blocks": point["missing_blocks"],
        "block_gaps": {b["block"]: b["gaps"] for b in point["blocks"] if b["gaps"]},
    }


def _decision(report, system, rate, allow_synthetic, allow_legacy):
    require(system in report["systems"], "unknown gate system")
    points = report["systems"][system]["points"]
    require(any(p["rate_mrps"] == rate for p in points), "gate rate is not in planned grid")
    prefix = [p for p in points if p["rate_mrps"] <= rate]
    if report["evidence"] == "synthetic" and not allow_synthetic:
        return "synthetic_evidence", 2, None
    if (report["evidence"] == "measured" and not allow_legacy
            and report["arrival_evidence"] != "client_dispatch_offsets"):
        return "dispatch_evidence_required", 2, None
    # Evidence gaps take precedence over failures. Within each reason, show
    # the first rate that blocks the requested prefix, not just the target.
    for layer, state, code in (("observed", "incomplete", 2), ("observed", "fail", 1),
                               ("reliability", "fail", 1), ("reliability", "inconclusive", 2)):
        if layer == "reliability" and layer not in report:
            continue
        for point in prefix:
            result = point if layer == "observed" else point[layer]
            if result["status"] != state:
                continue
            blocker = {"layer": layer, "rate_mrps": point["rate_mrps"]}
            if state == "incomplete":
                blocker.update(_gaps(point))
            elif layer == "observed":
                blocker["limiting_block"] = point["limiting_block"]
                blocker["worst_pass_bps_floor"] = point["worst_pass_bps_floor"]
            else:
                blocker.update(lower_bps=result["lower_bps"], upper_bps=result["upper_bps"])
            return state, code, blocker
    return "pass", 0, None


def gate(report, system, rate, allow_synthetic, allow_legacy=False):
    return _decision(report, system, rate, allow_synthetic, allow_legacy)[:2]


def decision_record(report, sources):
    """Keep the gate evidence for the requested prefix without per-request details."""
    decision = report["gate"]
    system = report["systems"][decision["system"]]
    record = {
        **sources,
        "gate": decision,
        "evidence": report["evidence"],
        "arrival_evidence": report["arrival_evidence"],
        "target_pass_bps": report["target_pass_bps"],
        "mix_method": report["mix_method"],
        "points": [],
    }
    if "reliability" in report:
        record["reliability"] = report["reliability"]
    for point in system["points"]:
        if point["rate_mrps"] > decision["rate_mrps"]:
            break
        entry = {
            key: point[key] for key in ("rate_mrps", "status", "worst_pass_bps_floor",
                                        "limiting_block", "reliability") if key in point
        }
        if point["status"] == "incomplete":
            entry.update(_gaps(point))
        record["points"].append(entry)
    return record


def gate_markdown(report):
    decision = report["gate"]
    lines = ["", f"Gate: **{decision['status']}** for `{decision['system']}` "
                 f"through {decision['rate_mrps']} mRPS."]
    blocker = decision["blocker"]
    if blocker is None:
        return lines
    lines.append(f"Blocking {blocker['layer']} point: {blocker['rate_mrps']} mRPS.")
    if "missing_blocks" in blocker:
        if blocker["missing_blocks"]:
            lines.append("Missing blocks: " + ", ".join(blocker["missing_blocks"]) + ".")
        lines.extend(f"Block `{key}`: {', '.join(gaps)}." for key, gaps in blocker["block_gaps"].items())
    elif "limiting_block" in blocker:
        lines.append(f"Limiting block: `{blocker['limiting_block']}` "
                     f"({blocker['worst_pass_bps_floor']} bps, worst mix).")
        points = report["systems"][decision["system"]]["points"]
        point = next(p for p in points if p["rate_mrps"] == blocker["rate_mrps"])
        block = next(b for b in point["blocks"] if b["block"] == blocker["limiting_block"])
        lines.extend(("", "| Stratum | Worst share (bps) | Joint passes / attempts | Errors | "
                      "TTFT misses | E2E misses | TPOT misses | Short outputs |",
                      "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |"))
        for key, row in block["strata"].items():
            lines.append(f"| `{key}` | {block['worst_mix']['share_bps'][key]} | "
                         f"{row['compliant']} / {row['attempts']} | {row['errors']} | "
                         f"{row['ttft_misses']} | {row['e2e_misses']} | {row['tpot_misses']} | "
                         f"{row['short_outputs']} |")
        lines.extend(("", "Miss counts can overlap. Joint attainment counts each attempt once."))
    else:
        lines.append(f"Run-level interval: {blocker['lower_bps']}–{blocker['upper_bps']} bps.")
    return lines


def grid_csv(report):
    """Write every planned point. An empty value and a measured zero differ."""
    stream = io.StringIO(newline="")
    rows = csv.writer(stream, lineterminator="\r\n")
    rows.writerow([
        "study_sha256", "evidence", "arrival_evidence", "system", "rate_mrps",
        "target_pass_bps", "worst_pass_bps_floor", "status", "in_observed_pass_prefix",
        "reliability_target_bps", "reliability_status", "passes", "n", "lower_bps", "upper_bps",
        "gate_status", "gate_criterion", "blocker_layer", "blocker_rate_mrps",
    ])
    gate_info = report.get("gate", {})
    for system, result in report["systems"].items():
        for point in result["points"]:
            rate = point["rate_mrps"]
            at_target = system == gate_info.get("system") and rate == gate_info.get("rate_mrps")
            decision = gate_info if at_target else {}
            blocker = decision.get("blocker") or {}
            reliability = point.get("reliability", {})
            rows.writerow([
                report["study_sha256"], report["evidence"], report["arrival_evidence"], system, rate,
                report["target_pass_bps"], point["worst_pass_bps_floor"], point["status"],
                int(point["in_observed_pass_prefix"]), report.get("reliability", {}).get("target_bps"),
                reliability.get("status"), reliability.get("passes"), reliability.get("n"),
                reliability.get("lower_bps"), reliability.get("upper_bps"),
                decision.get("status"), decision.get("criterion"), blocker.get("layer"), blocker.get("rate_mrps"),
            ])
    return stream.getvalue()


def markdown(report):
    lines = ["# Inference capacity evidence", "",
             f"- Evidence: **{report['evidence']}**",
             f"- Model / workload: `{report['model']}` / `{report['workload']}`",
             f"- Protocol: `{report['protocol']}`",
             f"- Arrival evidence: `{report['arrival_evidence']}`",
             f"- Joint pass target: `{report['target_pass_bps']}` bps",
             f"- Study SHA-256: `{report['study_sha256']}`"]
    if "plan_sha256" in report:
        lines.append(f"- Matched plan SHA-256: `{report['plan_sha256']}`")
    if "environment_binding" in report:
        lines.append(f"- Matched sidecar SHA-256: `{report['environment_file_sha256']}` "
                     f"(`{report['environment_binding']}`)")
    if "gate" in report:
        lines.extend(gate_markdown(report))
    lines.extend(("", "| System | Target RPS | Reweighted worst pass (bps, floor) | Point | Within observed pass prefix |",
                  "| --- | ---: | ---: | --- | --- |"))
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
    lines.extend(("", "Mix bounds are conditional reweightings, not reruns at alternative traffic shares. "
                  "Only planned grid points are evaluated; this is not a production guarantee."))
    return "\n".join(lines) + "\n"


def main(argv=None):
    parser = argparse.ArgumentParser(prog="load-envelope", allow_abbrev=False)
    add_study_arguments(parser)
    parser.add_argument("--format", choices=("json", "markdown", "decision", "csv"), default="json",
                        help="decision emits compact gate JSON, csv emits one row per planned point")
    parser.add_argument("--gate-system")
    parser.add_argument("--gate-rate-mrps", type=int)
    parser.add_argument("--allow-synthetic-gate", action="store_true")
    parser.add_argument("--allow-legacy-scheduled-only", action="store_true",
                        help="explicitly allow a measured v1 gate without dispatch evidence")
    parser.add_argument("--block-reliability-bps", type=int,
                        help="enable simultaneous reliability inference for independent repeated runs")
    parser.add_argument("--family-alpha-bps", type=int, help="family error budget in bps (default: 500)")
    parser.add_argument("--assume-independent-repeats", action="store_true")
    args = parser.parse_args(argv)
    try:
        require((args.gate_system is None) == (args.gate_rate_mrps is None),
                "specify both gate system and rate")
        require(not (args.allow_synthetic_gate or args.allow_legacy_scheduled_only) or args.gate_system is not None,
                "gate options require a gate")
        require(args.format != "decision" or args.gate_system is not None,
                "decision format requires a gate system and rate")
        if args.block_reliability_bps is None:
            require(args.family_alpha_bps is None and not args.assume_independent_repeats,
                    "inference options require block reliability mode")
        report, sources = read_report(args)
        if args.block_reliability_bps is not None:
            alpha = 500 if args.family_alpha_bps is None else args.family_alpha_bps
            analyze_reliability(report, args.block_reliability_bps, alpha,
                                assume_independent=args.assume_independent_repeats)
        report.update(sources)
        code = 0
        if args.gate_system is not None:
            status, code, blocker = _decision(report, args.gate_system, args.gate_rate_mrps,
                                              args.allow_synthetic_gate, args.allow_legacy_scheduled_only)
            report["gate"] = {"system": args.gate_system, "rate_mrps": args.gate_rate_mrps, "status": status,
                              "blocker": blocker,
                              "criterion": "observed_prefix_and_independent_run_reliability"
                              if "reliability" in report else "observed_prefix"}
        if args.format == "decision":
            report = decision_record(report, sources)
        if args.format == "markdown":
            output = markdown(report)
        elif args.format == "csv":
            output = grid_csv(report)
        else:
            output = json.dumps(report, sort_keys=True, indent=2, ensure_ascii=True) + "\n"
    except EvidenceError as exc:
        print(f"load-envelope: {exc}", file=sys.stderr)
        return 2
    sys.stdout.buffer.write(output.encode("utf-8"))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
