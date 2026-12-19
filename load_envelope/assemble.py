"""Assemble independently captured runs against an explicit study plan."""

import argparse
from pathlib import Path
import sys

from .artifacts import LIMIT, read_study, write_new_json
from .study import EvidenceError, analyze, require, shape


def assemble(plan, runs):
    shape(plan, "schema_version design", "plan")
    study = {**plan, "runs": runs}
    analyze(study)
    return {**plan, "runs": sorted(runs, key=lambda r: (r["system"], r["rate_mrps"], r["block"]))}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--plan", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("run", nargs="+", type=Path)
    args = parser.parse_args(argv)
    try:
        plan, _ = read_study(args.plan)
        require(len(args.run) <= 24_000, "too many run files")
        require(sum(path.stat().st_size for path in args.run) <= LIMIT,
                "combined run files exceed 32 MiB")
        runs = [read_study(path)[0] for path in args.run]
        write_new_json(args.output, assemble(plan, runs))
    except EvidenceError as exc:
        print(f"load-envelope assemble: {exc}", file=sys.stderr)
        return 2
    except OSError:
        print("load-envelope assemble: unreadable input or output is not a new writable file", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
