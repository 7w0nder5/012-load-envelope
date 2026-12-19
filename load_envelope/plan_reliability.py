"""Plan independent repeated runs before collecting any reliability data."""

import argparse
from fractions import Fraction
import json

from .reliability import minimum_perfect_repeats, upper_tail
from .study import BPS, EvidenceError, floor, integer, require


def plan(target_bps, family_alpha_bps, cells, true_pass_bps, repeat_counts):
    integer(target_bps, 1, BPS - 1, "block reliability target")
    integer(family_alpha_bps, 1, 2000, "family alpha")
    integer(cells, 1, 1200, "planned cells")
    integer(true_pass_bps, target_bps + 1, BPS, "assumed true repeat pass rate")
    require(bool(repeat_counts), "declare at least one repeat count")
    alpha = Fraction(family_alpha_bps, 2 * BPS * cells)
    rows = []
    for n in sorted(set(integer(x, 2, 200, "repeat count") for x in repeat_counts)):
        lo, hi = 0, n + 1
        while lo + 1 < hi:
            mid = (lo + hi) // 2
            if upper_tail(n, mid, target_bps) <= alpha:
                hi = mid
            else:
                lo = mid
        rows.append({"repeats": n, "min_passing_repeats": hi if hi <= n else None,
                     "reliability_only_power_bps_floor": floor(BPS * upper_tail(n, hi, true_pass_bps)),
                     "combined_gate_power_bps_floor": floor(BPS * Fraction(true_pass_bps, BPS)**n)
                     if hi <= n else 0})
    return {"family_cells": cells, "target_bps": target_bps, "family_alpha_bps": family_alpha_bps,
            "assumed_true_repeat_pass_bps": true_pass_bps,
            "min_all_pass_repeats_within_200": minimum_perfect_repeats(target_bps, alpha), "rows": rows}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--target-bps", required=True, type=int)
    parser.add_argument("--family-alpha-bps", type=int, default=500)
    parser.add_argument("--cells", required=True, type=int)
    parser.add_argument("--true-pass-bps", required=True, type=int)
    parser.add_argument("repeat_counts", nargs="+", type=int)
    try:
        print(json.dumps(plan(**vars(parser.parse_args(argv))), sort_keys=True, indent=2))
    except EvidenceError as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
