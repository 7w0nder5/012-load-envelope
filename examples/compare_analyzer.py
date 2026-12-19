"""Alternate two analyzer checkouts on the same input and compare decisions."""

import argparse
import hashlib
import json
from pathlib import Path
import statistics
import subprocess
import sys
from time import perf_counter_ns

from load_envelope.artifacts import write_new_json


def decisions(report):
    fields = ("rate_mrps", "status", "in_observed_pass_prefix", "missing_blocks", "worst_pass_bps_floor",
              "limiting_block", "blocks")
    return {system: {"observed_grid_rate_mrps": row["observed_grid_rate_mrps"],
                     "points": [{key: point[key] for key in fields} for point in row["points"]]}
            for system, row in report["systems"].items()}


def one(checkout, study):
    start = perf_counter_ns()
    proc = subprocess.run([sys.executable, "-B", "-m", "load_envelope", str(study)], cwd=checkout,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60, check=True)
    elapsed_ms = (perf_counter_ns() - start) / 1_000_000
    return elapsed_ms, decisions(json.loads(proc.stdout))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", type=Path, required=True)
    parser.add_argument("--new", type=Path, required=True)
    parser.add_argument("--study", type=Path, required=True)
    parser.add_argument("--rounds", type=int, default=12)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args(argv)
    if not 3 <= args.rounds <= 60:
        parser.error("rounds must be between 3 and 60")
    study = args.study.resolve()
    checkouts = {"base": args.base.resolve(), "new": args.new.resolve()}
    expected = one(checkouts["base"], study)[1]
    if one(checkouts["new"], study)[1] != expected:
        parser.error("baseline and new decisions differ; timings are not comparable")
    timings = {name: [] for name in checkouts}
    for index in range(args.rounds):
        order = ("base", "new") if index % 2 == 0 else ("new", "base")
        for name in order:
            ms, result = one(checkouts[name], study)
            if result != expected:
                parser.error("analysis decision changed during benchmark")
            timings[name].append(ms)
    pairs = [n / b for b, n in zip(timings["base"], timings["new"])]
    report = {"study_sha256": hashlib.sha256(study.read_bytes()).hexdigest(),
              "rounds": args.rounds, "decisions_equal": True,
              "median_ms": {name: round(statistics.median(series), 3) for name, series in timings.items()},
              "paired_median_ratio_new_over_base": round(statistics.median(pairs), 4),
              "wall_ms": {name: [round(x, 3) for x in series] for name, series in timings.items()}}
    if args.output is not None:
        write_new_json(args.output, report)
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
