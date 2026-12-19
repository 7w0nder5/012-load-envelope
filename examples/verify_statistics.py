"""Cross-check exact outward interval endpoints with optional SciPy 1.18.1."""

from fractions import Fraction
import json
from math import ceil, floor, isfinite

from load_envelope.reliability import lower_bound_bps
from load_envelope.study import BPS


TAIL_DENOMINATORS = (10, 20, 40, 100, 200, 240, 1000, 2000, 10000, 100000, 1000000, 100000000)
TOLERANCE_BPS = 2e-7


def crosscheck(beta_ppf):
    summary = dict(cells=0, endpoints=0, edge_endpoints=0, integer_mismatches=0,
                   outward_violations=0, boundary_failures=0, max_gap_bps=0.0,
                   max_inward_drift_bps=0.0)
    for n in range(2, 201):
        counts = sorted({0, 1, n // 10, n // 4, n // 2, (3 * n) // 4, (9 * n) // 10, n - 1, n})
        needed = set(counts) | {n - k for k in counts}
        for denominator in TAIL_DENOMINATORS:
            alpha = Fraction(1, denominator)
            tail = float(alpha)
            bounds = {k: lower_bound_bps(n, k, alpha) for k in needed}
            for k in counts:
                lo, hi = bounds[k], BPS - bounds[n - k]
                ref_lo = 0.0 if k == 0 else beta_ppf(tail, k, n - k + 1) * BPS
                ref_hi = BPS if k == n else beta_ppf(1 - tail, k + 1, n - k) * BPS
                if not (isfinite(ref_lo) and isfinite(ref_hi)):
                    raise ArithmeticError(f"non-finite beta quantile: n={n}, k={k}, alpha={alpha}")
                summary["cells"] += 1
                summary["endpoints"] += 2
                summary["edge_endpoints"] += 2 * (k in (0, n))
                summary["boundary_failures"] += (k == 0 and lo != 0) or (k == n and hi != BPS)
                summary["integer_mismatches"] += (lo != floor(ref_lo + TOLERANCE_BPS))
                summary["integer_mismatches"] += (hi != ceil(ref_hi - TOLERANCE_BPS))
                for gap in (ref_lo - lo, hi - ref_hi):
                    summary["max_gap_bps"] = max(summary["max_gap_bps"], float(gap))
                    summary["max_inward_drift_bps"] = max(summary["max_inward_drift_bps"], float(-gap))
                    summary["outward_violations"] += not (-TOLERANCE_BPS <= gap < 1 + TOLERANCE_BPS)
    return summary


def main():
    from scipy import __version__
    from scipy.stats import beta

    summary = crosscheck(beta.ppf)
    print(json.dumps({"scipy_version": __version__, "tolerance_bps": TOLERANCE_BPS, **summary}, indent=2))
    return int(any(summary[key] for key in ("integer_mismatches", "outward_violations", "boundary_failures")))


if __name__ == "__main__":
    raise SystemExit(main())
