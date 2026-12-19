"""Exact coverage stress: independent repeats vs a shared latent host state."""

from fractions import Fraction
from math import comb
import json

from load_envelope.reliability import lower_bound_bps
from load_envelope.study import BPS, floor


def miss_probability(n, conditional_p_bps, target_p_bps, tail_alpha):
    bounds = [(lower_bound_bps(n, k, tail_alpha), BPS - lower_bound_bps(n, n - k, tail_alpha))
              for k in range(n + 1)]
    return Fraction(sum(comb(n, k) * conditional_p_bps**k * (BPS - conditional_p_bps)**(n - k)
                        for k, (lo, hi) in enumerate(bounds) if not lo <= target_p_bps <= hi), BPS**n)


def stress():
    n, marginal, tail = 40, 9000, Fraction(1, 40)
    # One latent host state is sampled per study; it is shared across all repeats.
    # Marginal pass chance is 0.5 * 0.8 + 0.5 * 1.0 = 0.9 in both scenarios.
    iid = miss_probability(n, marginal, marginal, tail)
    correlated = (miss_probability(n, 8000, marginal, tail) +
                  miss_probability(n, 10_000, marginal, tail)) / 2
    return {"evidence": "analytic_counterexample", "repeats": n, "marginal_pass_bps": marginal,
            "iid_noncoverage_bps_floor": floor(BPS * iid),
            "shared_state_noncoverage_bps_floor": floor(BPS * correlated)}


if __name__ == "__main__":
    print(json.dumps(stress(), indent=2, sort_keys=True))
