"""A counterexample: reweighting fixed observations cannot predict queue feedback."""

from fractions import Fraction
import json
import random

from examples.demo import study
from load_envelope.study import analyze


def queue_study(long_count):
    fixture = study()
    d = fixture["design"]
    d.update(systems=["one-worker"], rates_mrps=[5000], min_attempts_per_stratum=20)
    # Per-request token service is illustrative, not derived from hardware.
    for s in d["strata"].values():
        s.update(max_ttft_ms=300, max_e2e_ms=750, max_tpot_ms=50)
    fixture["runs"] = []
    for seed, block in enumerate(d["blocks"]):
        arrivals = ["long"] * long_count + ["short"] * (100 - long_count)
        random.Random(seed).shuffle(arrivals)
        available = 0
        rows = []
        for i, group in enumerate(arrivals):
            at = i * 200
            start = max(at, available)
            service = 360 if group == "long" else 60
            available = start + service
            rows.append(dict(id=f"r{i}", stratum=group, status="ok", ttft_ms=start + 20 - at,
                             e2e_ms=available - at, output_tokens=16))
        fixture["runs"].append(dict(system="one-worker", rate_mrps=5000, block=block, protocol=d["protocol"],
                                    window_ms=20_000, scheduled_attempts=100, requests=rows))
    return fixture


def experiment():
    base = analyze(queue_study(20))["systems"]["one-worker"]["points"][0]
    shifted = analyze(queue_study(80))["systems"]["one-worker"]["points"][0]
    rows = []
    for old, new in zip(base["blocks"], shifted["blocks"]):
        shares = {"long": 8000, "short": 2000}
        projected = sum(shares[key] * Fraction(c["compliant"], c["attempts"])
                        for key, c in old["strata"].items())
        replayed = sum(c["compliant"] for c in new["strata"].values()) * 100
        rows.append(dict(block=old["block"], reweighted_pass_bps=int(projected),
                         new_simulation_pass_bps=replayed))
    return {"evidence": "synthetic_discrete_event", "rate_mrps": 5000, "blocks": rows}


if __name__ == "__main__":
    print(json.dumps(experiment(), indent=2, sort_keys=True))
