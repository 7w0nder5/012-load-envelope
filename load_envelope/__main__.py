import argparse
import hashlib
import json
from pathlib import Path
import sys

from .study import EvidenceError, analyze, require

LIMIT = 32 * 1024 * 1024


def unique_object(pairs):
    value = dict(pairs)
    require(len(pairs) == len(value), "duplicate JSON member")
    return value


def reject_constant(_):
    raise EvidenceError("non-JSON number")


def read_study(path):
    try:
        require(path.is_file(), "expected a regular study file")
        with path.open("rb") as file:
            data = file.read(LIMIT + 1)
        require(len(data) <= LIMIT, "study exceeds 32 MiB")
        raw = json.loads(data.decode("utf-8"), object_pairs_hook=unique_object, parse_constant=reject_constant)
    except EvidenceError:
        raise
    except (ValueError, OSError, RecursionError):
        raise EvidenceError("unreadable study or invalid UTF-8 JSON") from None
    return raw, hashlib.sha256(data).hexdigest()


def gate(report, system, rate, allow_synthetic):
    require(system in report["systems"], "unknown gate system")
    points = report["systems"][system]["points"]
    require(any(p["rate_mrps"] == rate for p in points), "gate rate is not in planned grid")
    prefix = [p for p in points if p["rate_mrps"] <= rate]
    if report["evidence"] == "synthetic" and not allow_synthetic:
        return "synthetic_evidence", 2
    if any(p["status"] == "incomplete" for p in prefix):
        return "incomplete", 2
    if not prefix[-1]["in_observed_pass_prefix"]:
        return "fail", 1
    return "pass", 0


def markdown(report):
    lines = ["# Inference capacity evidence", "",
             f"- Evidence: **{report['evidence']}**",
             f"- Model / workload: `{report['model']}` / `{report['workload']}`",
             f"- Protocol: `{report['protocol']}`",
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
    args = parser.parse_args(argv)
    try:
        require((args.gate_system is None) == (args.gate_rate_mrps is None),
                "specify both gate system and rate")
        require(not args.allow_synthetic_gate or args.gate_system is not None,
                "synthetic gate flag requires a gate")
        raw, digest = read_study(args.study)
        report = analyze(raw)
        report["study_sha256"] = digest
        code = 0
        if args.gate_system is not None:
            status, code = gate(report, args.gate_system, args.gate_rate_mrps, args.allow_synthetic_gate)
            report["gate"] = {"system": args.gate_system, "rate_mrps": args.gate_rate_mrps, "status": status}
        output = (markdown(report) if args.format == "markdown"
                  else json.dumps(report, sort_keys=True, indent=2, ensure_ascii=True) + "\n")
    except EvidenceError as exc:
        print(f"load-envelope: {exc}", file=sys.stderr)
        return 2
    sys.stdout.buffer.write(output.encode("utf-8"))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
