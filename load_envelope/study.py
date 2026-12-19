"""Versioned study contracts and offline capacity analysis."""

from dataclasses import dataclass
from collections import Counter
from fractions import Fraction
import hashlib
import json
import re

BPS = 10_000
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,79}\Z")
REQUEST_KEYS = frozenset("id stratum status ttft_ms e2e_ms output_tokens".split())
TIMED_REQUEST_KEYS = REQUEST_KEYS | {"arrival_offset_ms", "dispatch_offset_ms"}


class EvidenceError(ValueError):
    pass


def require(condition, message):
    if not condition:
        raise EvidenceError(message)


def shape(value, keys, where):
    expected = set(keys.split()) if isinstance(keys, str) else keys
    require(isinstance(value, dict) and value.keys() == expected, f"{where}: unexpected fields")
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


def _reused_payloads(blocks):
    counts = Counter(block["capture_fingerprint"] for block in blocks)
    return {digest for digest, count in counts.items() if count > 1}


def reused_capture_fingerprints(systems):
    return _reused_payloads(block for system in systems
                            for point in system["points"] for block in point["blocks"])


def pair_gap(left, right, reused):
    """Explain missing, ineligible or repeated payloads before schedule checks."""
    for row in (left, right):
        if row is not None and (row["capture_fingerprint"] in reused or "reused_capture_payload" in row["gaps"]):
            return "reused_capture_payload"
    if left is None or right is None or left["gaps"] or right["gaps"]:
        return "missing_or_ineligible_capture"
    return None


def measure(run, strata, minimum, tolerance, dispatch_lag_budget=None):
    window = integer(run["window_ms"], 1, 86_400_000, "window_ms")
    attempts = sequence(run["requests"], "run.requests")
    scheduled = integer(run["scheduled_attempts"], 0, 100_000, "scheduled_attempts")
    require(scheduled == len(attempts), "request rows do not match scheduled_attempts")
    counts = {key: dict(attempts=0, compliant=0, errors=0, ttft_misses=0,
                        e2e_misses=0, tpot_misses=0, short_outputs=0) for key in sorted(strata)}
    ids = set()
    dispatch_in_window = 0
    late_dispatches = 0
    lags = []
    payload = []
    keys = REQUEST_KEYS if dispatch_lag_budget is None else TIMED_REQUEST_KEYS
    for row in attempts:
        shape(row, keys, "request")
        request_id = name(row["id"], "request.id")
        require(request_id not in ids, "duplicate request ID within run")
        ids.add(request_id)
        key = name(row["stratum"], "request.stratum")
        require(key in strata, "unknown request stratum")
        s, c = strata[key], counts[key]
        c["attempts"] += 1
        status = row["status"]
        if dispatch_lag_budget is not None:
            arrival = integer(row["arrival_offset_ms"], 0, window - 1, "arrival_offset_ms")
            dispatch = row["dispatch_offset_ms"]
            if dispatch is None:
                require(status == "error", "an undispatched request cannot succeed")
                late_dispatches += 1
            else:
                integer(dispatch, arrival, 172_800_000, "dispatch_offset_ms")
                dispatch_in_window += dispatch < window
                late_dispatches += dispatch >= window or dispatch - arrival > dispatch_lag_budget
                lags.append(dispatch - arrival)
        metrics = (row["ttft_ms"], row["e2e_ms"], row["output_tokens"])
        if status == "error":
            require(metrics == (None, None, None), "error request must have null metrics")
            c["errors"] += 1
            if dispatch_lag_budget is not None:
                payload.append((arrival, -1 if dispatch is None else dispatch, key, -1, -1, -1))
            continue
        require(status == "ok", "unknown request status")
        start = integer(metrics[0], 0, 86_400_000, "ttft_ms")
        end = integer(metrics[1], start, 86_400_000, "e2e_ms")
        tokens = integer(metrics[2], 1, 10_000_000, "output_tokens")
        if dispatch_lag_budget is not None:
            payload.append((arrival, dispatch, key, start, end, tokens))
        misses = (start > s.max_ttft_ms, end > s.max_e2e_ms,
                  tokens > 1 and end - start > s.max_tpot_ms * (tokens - 1),
                  tokens < s.min_output_tokens)
        for field, missed in zip(("ttft_misses", "e2e_misses", "tpot_misses", "short_outputs"), misses):
            c[field] += missed
        c["compliant"] += not any(misses)

    actual = Fraction((len(attempts) if dispatch_lag_budget is None else dispatch_in_window) * 1_000_000, window)
    target = run["rate_mrps"]
    gaps = []
    if abs(actual - target) * BPS > target * tolerance:
        gaps.append("arrival_rate_outside_tolerance")
    if late_dispatches:
        gaps.append("missing_or_late_dispatch")
    gaps.extend(f"insufficient_stratum:{key}" for key, c in counts.items() if c["attempts"] < minimum)
    result = {"block": run["block"], "window_ms": window, "actual_rate_mrps_floor": floor(actual),
              "strata": counts, "gaps": gaps, "worst_mix": None, "best_mix": None}
    if dispatch_lag_budget is not None:
        # Exact clone check ignores request IDs, labels on the run, and input row order.
        fingerprint = hashlib.sha256(json.dumps([window, sorted(payload)], separators=(",", ":")).encode("ascii"))
        schedule = hashlib.sha256(json.dumps([window, sorted(item[0] for item in payload)],
                                             separators=(",", ":")).encode("ascii"))
        offered_schedule = hashlib.sha256(json.dumps([window, sorted((item[0], item[2]) for item in payload)],
                                                     separators=(",", ":")).encode("ascii"))
        lags.sort()
        result.update(capture_id=run["capture_id"], dispatch_in_window=dispatch_in_window,
                      missing_or_late_dispatches=late_dispatches, capture_fingerprint=fingerprint.hexdigest(),
                      arrival_schedule_fingerprint=schedule.hexdigest(),
                      offered_schedule_fingerprint=offered_schedule.hexdigest(),
                      dispatch_lag_ms={"p95_nearest_rank": lags[(95 * len(lags) + 99) // 100 - 1] if lags else None,
                                       "max": lags[-1] if lags else None})
    if not gaps:
        ratios = {key: Fraction(c["compliant"], c["attempts"]) for key, c in counts.items()}
        for field, maximize in (("worst_mix", False), ("best_mix", True)):
            value, shares = extreme_mix(ratios, strata, maximize=maximize)
            result[field] = {"pass_bps_floor": floor(value), "share_bps": shares}
    return result


def analyze(raw):
    shape(raw, "schema_version design runs", "study")
    version = integer(raw["schema_version"], 1, 2, "schema_version")
    design_keys = "model workload protocol evidence systems rates_mrps blocks arrival_tolerance_bps " \
                  "min_attempts_per_stratum target_pass_bps strata"
    if version == 2:
        design_keys += " dispatch_lag_budget_ms"
    d = shape(raw["design"], design_keys, "design")
    name(d["model"], "model")
    name(d["workload"], "workload")
    name(d["protocol"], "protocol")
    require(d["evidence"] in ("synthetic", "measured"), "evidence must be synthetic or measured")
    systems = sorted(unique([name(v, "system") for v in sequence(d["systems"], "systems", 20)], "systems"))
    blocks = sorted(unique([name(v, "block") for v in sequence(d["blocks"], "blocks", 200)], "blocks"))
    rates = sorted(unique([integer(v, 1, 1_000_000_000, "rate_mrps")
                           for v in sequence(d["rates_mrps"], "rates_mrps", 60)], "rates_mrps"))
    require(systems and rates and len(blocks) >= 2, "need a system, a rate, and at least two blocks")
    tolerance = integer(d["arrival_tolerance_bps"], 0, 5_000, "arrival_tolerance_bps")
    minimum = integer(d["min_attempts_per_stratum"], 1, 100_000, "min_attempts_per_stratum")
    threshold = integer(d["target_pass_bps"], 1, BPS, "target_pass_bps")
    dispatch_lag_budget = (integer(d["dispatch_lag_budget_ms"], 0, 60_000, "dispatch_lag_budget_ms")
                           if version == 2 else None)
    strata = parse_strata(d["strata"])
    observed = {}
    capture_ids = set()
    for run in sequence(raw["runs"], "runs", 24_000):
        run_keys = "system rate_mrps block protocol window_ms scheduled_attempts requests"
        if version == 2:
            run_keys += " capture_id"
        shape(run, run_keys, "run")
        require(run["protocol"] == d["protocol"], "run does not match the study protocol ID")
        system = name(run["system"], "run.system")
        block = name(run["block"], "run.block")
        rate = integer(run["rate_mrps"], 1, 1_000_000_000, "run.rate_mrps")
        require(system in systems and rate in rates and block in blocks, "run outside planned grid")
        key = (system, rate, block)
        require(key not in observed, "duplicate planned run")
        if version == 2:
            capture_id = name(run["capture_id"], "capture_id")
            require(capture_id not in capture_ids, "capture_id reused across runs")
            capture_ids.add(capture_id)
        observed[key] = measure(run, strata, minimum, tolerance, dispatch_lag_budget)

    if version == 2 and d["evidence"] == "measured":
        # Quarantine every copy, not just the last one encountered: an input
        # permutation must never choose which system gets credit for a capture.
        reused = _reused_payloads(observed.values())
        for block_result in observed.values():
            if block_result["capture_fingerprint"] in reused:
                block_result["gaps"].append("reused_capture_payload")
                block_result["worst_mix"] = block_result["best_mix"] = None

    report = {}
    for system in systems:
        observed_rate = None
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
                observed_rate = rate
            points.append({"rate_mrps": rate, "status": state, "in_observed_pass_prefix": prefix,
                           "missing_blocks": absent, "worst_pass_bps_floor": worst[0] if worst else None,
                           "limiting_block": worst[1] if worst else None, "blocks": data})
        report[system] = {"observed_grid_rate_mrps": observed_rate, "points": points}
    return {"schema_version": version, "model": d["model"], "workload": d["workload"],
            "protocol": d["protocol"], "evidence": d["evidence"],
            "arrival_evidence": "client_dispatch_offsets" if version == 2 else "scheduled_rows_only",
            "design": {**d, "systems": systems, "rates_mrps": rates, "blocks": blocks},
            "mix_method": "conditional_reweighting_not_retested",
            "target_pass_bps": threshold, "systems": report}
