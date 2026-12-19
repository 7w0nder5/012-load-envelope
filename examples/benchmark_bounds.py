"""Compare uncached exact interval computations from two local checkouts."""

import argparse
from fractions import Fraction
import json
from pathlib import Path
import statistics
import subprocess
import sys
from time import perf_counter_ns


def cases():
    for n in range(20, 201, 10):
        counts = sorted({1, n // 10, n // 4, n // 2, 3 * n // 4, 9 * n // 10, n})
        for k in counts:
            for denominator in (20, 240, 10_000, 1_000_000):
                yield n, k, Fraction(1, denominator)


def sample(checkout):
    # Run in a fresh interpreter; time the calculation, not imports or startup.
    sys.path.insert(0, str(checkout.resolve()))
    from load_envelope import reliability

    if Path(reliability.__file__).resolve().parent.parent != checkout.resolve():
        raise RuntimeError("expected the selected checkout's reliability module")
    work = list(cases())
    bound = reliability.lower_bound_bps.__wrapped__
    start = perf_counter_ns()
    answers = [bound(*args) for args in work]
    print(json.dumps({"ns": perf_counter_ns() - start, "answers": answers}))


def benchmark(base, new, rounds):
    expected = None
    samples = {"base": [], "new": []}
    for index in range(rounds):
        order = [("base", base), ("new", new)]
        if index % 2:
            order.reverse()
        for label, checkout in order:
            proc = subprocess.run([sys.executable, "-I", "-B", str(Path(__file__).resolve()),
                                   "--sample", str(checkout.resolve())],
                                  check=True, capture_output=True, timeout=120)
            result = json.loads(proc.stdout)
            if expected is None:
                expected = result["answers"]
            if result["answers"] != expected:
                raise RuntimeError("interval endpoints differ; refusing to report a speedup")
            samples[label].append(result["ns"])
    medians = {key: statistics.median(values) for key, values in samples.items()}
    return {"bounds_per_round": len(expected), "rounds": rounds, "all_equal": True,
            "elapsed_ns": samples, "median_ns": medians,
            "ratio_base_over_new": medians["base"] / medians["new"]}


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--base", type=Path)
    group.add_argument("--sample", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--new", type=Path, default=Path.cwd())
    parser.add_argument("--rounds", type=int, default=5)
    args = parser.parse_args()
    if args.sample is not None:
        sample(args.sample)
    else:
        if not 3 <= args.rounds <= 30:
            parser.error("rounds must be between 3 and 30")
        print(json.dumps(benchmark(args.base, args.new, args.rounds), indent=2))


if __name__ == "__main__":
    main()
