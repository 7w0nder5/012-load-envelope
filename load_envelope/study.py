"""Version 1 study contract and offline capacity analysis."""

from dataclasses import dataclass
from fractions import Fraction
import re

BPS = 10_000
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,79}\Z")


class EvidenceError(ValueError):
    pass


def require(condition, message):
    if not condition:
        raise EvidenceError(message)


def shape(value, keys, where):
    require(isinstance(value, dict) and set(value) == set(keys.split()), f"{where}: unexpected fields")
    return value


def integer(value, lo, hi, where):
    require(type(value) is int and lo <= value <= hi, f"{where}: expected integer in [{lo}, {hi}]")
    return value


def name(value, where):
    require(isinstance(value, str) and NAME.fullmatch(value), f"{where}: invalid identifier")
    return value


def sequence(value, where, limit=100_000):
    require(isinstance(value, list) and len(value) <= limit, f"{where}: expected bounded array")
    return value


def unique(values, where):
    require(len(values) == len(set(values)), f"{where}: duplicate value")
    return values


@dataclass(frozen=True)
class Stratum:
    min_share_bps: int
    max_share_bps: int
    max_ttft_ms: int
    max_e2e_ms: int
    max_tpot_ms: int
    min_output_tokens: int


def parse_strata(raw):
    require(isinstance(raw, dict) and 0 < len(raw) <= 40, "design.strata: expected 1–40 classes")
    result = {}
    for key, row in raw.items():
        name(key, "stratum")
        shape(row, "min_share_bps max_share_bps max_ttft_ms max_e2e_ms max_tpot_ms min_output_tokens", "stratum")
        result[key] = Stratum(
            integer(row["min_share_bps"], 0, BPS, "min_share_bps"),
            integer(row["max_share_bps"], 1, BPS, "max_share_bps"),
            integer(row["max_ttft_ms"], 1, 86_400_000, "max_ttft_ms"),
            integer(row["max_e2e_ms"], 1, 86_400_000, "max_e2e_ms"),
            integer(row["max_tpot_ms"], 1, 86_400_000, "max_tpot_ms"),
            integer(row["min_output_tokens"], 1, 10_000_000, "min_output_tokens"),
        )
        s = result[key]
        require(s.min_share_bps <= s.max_share_bps, "inverted mix bounds")
    require(sum(s.min_share_bps for s in result.values()) <= BPS <=
            sum(s.max_share_bps for s in result.values()), "infeasible mix bounds")
    return result


def extreme_mix(ratios, strata, maximize=False):
    """Exact linear optimum over share intervals intersected with sum(shares)=1."""
    shares = {key: strata[key].min_share_bps for key in sorted(strata)}
    remaining = BPS - sum(shares.values())
    for key in sorted(shares, key=lambda key: ((-1 if maximize else 1) * ratios[key], key)):
        extra = min(remaining, strata[key].max_share_bps - shares[key])
        shares[key] += extra
        remaining -= extra
    return sum(shares[key] * ratios[key] for key in shares), shares


def floor(n):
    return n.numerator // n.denominator


def measure(run, strata, minimum, tolerance):
    window = integer(run["window_ms"], 1, 86_400_000, "window_ms")
    attempts = sequence(run["requests"], "run.requests")
    scheduled = integer(run["scheduled_attempts"], 0, 100_000, "scheduled_attempts")
    require(scheduled == len(attempts), "request rows do not match scheduled_attempts")
    counts = {key: dict(attempts=0, compliant=0, errors=0, ttft_misses=0,
                        e2e_misses=0, tpot_misses=0, short_outputs=0) for key in sorted(strata)}
    ids = set()
    for row in attempts:
        shape(row, "id stratum status ttft_ms e2e_ms output_tokens", "request")
        request_id = name(row["id"], "request.id")
        require(request_id not in ids, "duplicate request ID within run")
        ids.add(request_id)
        key = name(row["stratum"], "request.stratum")
        require(key in strata, "unknown request stratum")
        s, c = strata[key], counts[key]
        c["attempts"] += 1
        status = row["status"]
        metrics = (row["ttft_ms"], row["e2e_ms"], row["output_tokens"])
        if status == "error":
            require(metrics == (None, None, None), "error request must have null metrics")
            c["errors"] += 1
            continue
        require(status == "ok", "unknown request status")
        start = integer(metrics[0], 0, 86_400_000, "ttft_ms")
        end = integer(metrics[1], start, 86_400_000, "e2e_ms")
        tokens = integer(metrics[2], 1, 10_000_000, "output_tokens")
        misses = (start > s.max_ttft_ms, end > s.max_e2e_ms,
                  tokens > 1 and end - start > s.max_tpot_ms * (tokens - 1),
                  tokens < s.min_output_tokens)
        for field, missed in zip(("ttft_misses", "e2e_misses", "tpot_misses", "short_outputs"), misses):
            c[field] += missed
        c["compliant"] += not any(misses)

    actual = Fraction(len(attempts) * 1_000_000, window)
    target = run["rate_mrps"]
    gaps = []
    if abs(actual - target) * BPS > target * tolerance:
        gaps.append("arrival_rate_outside_tolerance")
    gaps.extend(f"insufficient_stratum:{key}" for key, c in counts.items() if c["attempts"] < minimum)
    result = {"block": run["block"], "window_ms": window, "actual_rate_mrps_floor": floor(actual),
              "strata": counts, "gaps": gaps, "worst_mix": None, "best_mix": None}
    if not gaps:
        ratios = {key: Fraction(c["compliant"], c["attempts"]) for key, c in counts.items()}
        for field, maximize in (("worst_mix", False), ("best_mix", True)):
            value, shares = extreme_mix(ratios, strata, maximize=maximize)
            result[field] = {"pass_bps_floor": floor(value), "share_bps": shares}
    return result


def analyze(raw):
    shape(raw, "schema_version design runs", "study")
    integer(raw["schema_version"], 1, 1, "schema_version")
    d = shape(raw["design"], "model workload protocol evidence systems rates_mrps blocks arrival_tolerance_bps "
              "min_attempts_per_stratum target_pass_bps strata", "design")
    name(d["model"], "model")
    name(d["workload"], "workload")
    name(d["protocol"], "protocol")
    require(d["evidence"] in ("synthetic", "measured"), "evidence must be synthetic or measured")
    systems = sorted(unique([name(v, "system") for v in sequence(d["systems"], "systems", 20)], "systems"))
    blocks = sorted(unique([name(v, "block") for v in sequence(d["blocks"], "blocks", 20)], "blocks"))
    rates = sorted(unique([integer(v, 1, 1_000_000_000, "rate_mrps")
                           for v in sequence(d["rates_mrps"], "rates_mrps", 60)], "rates_mrps"))
    require(systems and rates and len(blocks) >= 2, "need a system, a rate, and at least two blocks")
    tolerance = integer(d["arrival_tolerance_bps"], 0, 5_000, "arrival_tolerance_bps")
    minimum = integer(d["min_attempts_per_stratum"], 1, 100_000, "min_attempts_per_stratum")
    threshold = integer(d["target_pass_bps"], 1, BPS, "target_pass_bps")
    strata = parse_strata(d["strata"])
    observed = {}
    for run in sequence(raw["runs"], "runs", 24_000):
        shape(run, "system rate_mrps block protocol window_ms scheduled_attempts requests", "run")
        require(run["protocol"] == d["protocol"], "run does not match the study protocol ID")
        system = name(run["system"], "run.system")
        block = name(run["block"], "run.block")
        rate = integer(run["rate_mrps"], 1, 1_000_000_000, "run.rate_mrps")
        require(system in systems and rate in rates and block in blocks, "run outside planned grid")
        key = (system, rate, block)
        require(key not in observed, "duplicate planned run")
        observed[key] = measure(run, strata, minimum, tolerance)

    report = {}
    for system in systems:
        certified = None
        prefix = True
        points = []
        for rate in rates:
            data = [observed[system, rate, b] for b in blocks if (system, rate, b) in observed]
            absent = [b for b in blocks if (system, rate, b) not in observed]
            complete = not absent and all(not result["gaps"] for result in data)
            worst = min((result["worst_mix"]["pass_bps_floor"], result["block"]) for result in data) if complete else None
            state = ("pass" if worst[0] >= threshold else "fail") if complete else "incomplete"
            prefix = prefix and state == "pass"
            if prefix:
                certified = rate
            points.append({"rate_mrps": rate, "status": state, "in_observed_pass_prefix": prefix,
                           "missing_blocks": absent, "worst_pass_bps_floor": worst[0] if worst else None,
                           "limiting_block": worst[1] if worst else None, "blocks": data})
        report[system] = {"observed_grid_rate_mrps": certified, "points": points}
    return {"schema_version": 1, "model": d["model"], "workload": d["workload"],
            "protocol": d["protocol"], "evidence": d["evidence"],
            "mix_method": "conditional_reweighting_not_retested",
            "target_pass_bps": threshold, "systems": report}
