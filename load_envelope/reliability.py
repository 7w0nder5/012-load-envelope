"""Exact run-level binomial inference; requests are not independent trials."""

from fractions import Fraction
from functools import lru_cache

from .study import BPS, integer, require, reused_capture_fingerprints


def _prefix_numerator(n, last, hit_weight, miss_weight, denominator):
    """Unnormalized Bin(n, hit_weight / BPS) mass from 0 through last."""
    if last < 0:
        return 0
    if last >= n:
        return denominator
    if hit_weight == 0:
        return denominator
    if miss_weight == 0:
        return 0
    term = miss_weight**n
    total = term
    for i in range(last):
        term = term * (n - i) * hit_weight // ((i + 1) * miss_weight)
        total += term
    return total


def _upper_tail_numerator(n, k, p_bps, denominator):
    """Exact unnormalized upper tail, summing the shorter side."""
    if k < 0:
        raise ValueError("k must be a non-negative integer")
    if k > n:
        return 0
    q_bps = BPS - p_bps
    if n - k + 1 <= k:
        # X >= k iff the number of failures is at most n - k.
        return _prefix_numerator(n, n - k, q_bps, p_bps, denominator)
    return denominator - _prefix_numerator(n, k - 1, p_bps, q_bps, denominator)


def upper_tail(n, k, p_bps):
    """P[Bin(n, p_bps/10000) >= k] with no floating-point decisions."""
    denominator = BPS**n
    return Fraction(_upper_tail_numerator(n, k, p_bps, denominator), denominator)


@lru_cache(maxsize=1024)
def lower_bound_bps(n, successes, tail_alpha):
    if not successes:
        return 0
    alpha = Fraction(tail_alpha)
    denominator = BPS**n
    threshold = alpha.numerator * denominator
    lo, hi = 0, BPS
    while lo + 1 < hi:
        mid = (lo + hi) // 2
        numerator = _upper_tail_numerator(n, successes, mid, denominator)
        if numerator * alpha.denominator <= threshold:
            lo = mid
        else:
            hi = mid
    return lo


def minimum_perfect_repeats(target_bps, tail_alpha, maximum=200):
    """Sample-size planning floor, not a promise that all repeats will pass."""
    threshold = Fraction(target_bps, BPS)
    tail = Fraction(1)
    for n in range(1, maximum + 1):
        tail *= threshold
        if tail <= tail_alpha:
            return n
    return None


def analyze_reliability(report, target_bps, family_alpha_bps, *, assume_independent=False):
    """Attach simultaneous outward-rounded bounds for the declared grid.

    A trial is a complete, independently repeated run. Its binary endpoint
    is the deterministic within-run reweighted SLO gate. No transport to a
    new traffic mix or to different deployment conditions is implied.
    """
    integer(target_bps, 1, BPS - 1, "block reliability target")
    integer(family_alpha_bps, 1, 2000, "family alpha")
    require(report["schema_version"] == 2, "reliability requires schema v2 capture evidence")
    require(assume_independent is True, "reliability requires an explicit independent-repeat assumption")
    # analyze() already quarantines *every* measured copy. Keep those gaps
    # visible and count the affected cells in the simultaneous error budget.
    # Synthetic fixtures may repeat by construction, but cannot inflate n.
    if report["evidence"] == "synthetic":
        require(not reused_capture_fingerprints(report["systems"].values()),
                "identical capture evidence reused across runs")
    cells = sum(len(system["points"]) for system in report["systems"].values())
    tail_alpha = Fraction(family_alpha_bps, BPS * 2 * cells)
    report["reliability"] = {
        "method": "clopper_pearson_bonferroni_independent_runs",
        "endpoint": "repeat_passes_conditional_reweighted_slo",
        "independence": "caller_assumed_not_verified",
        "target_bps": target_bps,
        "family_alpha_bps": family_alpha_bps,
        "planned_cells": cells,
        "min_all_pass_repeats_within_200": minimum_perfect_repeats(target_bps, tail_alpha),
        "per_tail_alpha": {"numerator": tail_alpha.numerator, "denominator": tail_alpha.denominator},
    }
    for system in report["systems"].values():
        prefix = True
        system["reliability_grid_rate_mrps"] = None
        for point in system["points"]:
            if point["status"] == "incomplete":
                result = {"status": "incomplete", "n": None, "passes": None,
                          "lower_bps": None, "upper_bps": None}
            else:
                n = len(point["blocks"])
                k = sum(block["worst_mix"]["pass_bps_floor"] >= report["target_pass_bps"]
                        for block in point["blocks"])
                lower = lower_bound_bps(n, k, tail_alpha)
                upper = BPS - lower_bound_bps(n, n - k, tail_alpha)
                result = {"status": "pass" if lower >= target_bps else
                          "fail" if upper < target_bps else "inconclusive",
                          "n": n, "passes": k, "lower_bps": lower, "upper_bps": upper}
            prefix = prefix and result["status"] == "pass"
            result["in_pass_prefix"] = prefix
            if prefix:
                system["reliability_grid_rate_mrps"] = point["rate_mrps"]
            point["reliability"] = result
    return report
