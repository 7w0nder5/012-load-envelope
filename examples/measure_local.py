"""Prespecified, exploratory two-mix study against a loopback llama.cpp server."""

import argparse
from pathlib import Path
import random
from time import monotonic_ns, sleep

from load_envelope.assemble import assemble
from load_envelope.artifacts import write_new_json
from load_envelope.llama_lab import capture, completion


def plan():
    return {"schema_version": 2, "design": dict(
        model="SmolLM2-135M-Instruct-Q4_K_M", workload="two-output-budgets-v1",
        protocol="llama-b13506-loopback-mix-v1", evidence="measured", systems=["long20", "long80"],
        rates_mrps=[2000, 4000, 8000], blocks=[f"repeat-{i}" for i in range(1, 5)],
        arrival_tolerance_bps=300, dispatch_lag_budget_ms=80, min_attempts_per_stratum=16,
        target_pass_bps=9000, strata={
            "short": dict(min_share_bps=2000, max_share_bps=8000, max_ttft_ms=200,
                          max_e2e_ms=800, max_tpot_ms=30, min_output_tokens=16),
            "long": dict(min_share_bps=2000, max_share_bps=8000, max_ttft_ms=400,
                         max_e2e_ms=2400, max_tpot_ms=35, min_output_tokens=96),
        })}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args(argv)
    if not 1024 <= args.port <= 65_535:
        parser.error("port outside 1024–65535")
    args.output_dir.mkdir()
    spec = plan()
    write_new_json(args.output_dir / "plan.json", spec)
    deck = spec["design"]
    for group in ("short", "long"):
        if completion(args.port, 10, monotonic_ns(), 0, group, 0)["status"] != "ok":
            parser.error("warmup failed; check the local native SSE server")
    runs = []
    for index, block in enumerate(deck["blocks"], 1):
        schedule = [(system, rate) for system in deck["systems"] for rate in deck["rates_mrps"]]
        random.Random(3271 + index).shuffle(schedule)
        for system, rate in schedule:
            sleep(1)
            run = capture(args.port, system, rate, block, deck["protocol"], 80,
                          2000 if system == "long20" else 8000, 773 + index, 16, 10)
            write_new_json(args.output_dir / f"{block}-{system}-{rate}.json", run)
            runs.append(run)
            errors = sum(r["status"] == "error" for r in run["requests"])
            print(f"{block} {system} {rate} mRPS: {errors} errors / 80 attempts", flush=True)
    write_new_json(args.output_dir / "study.json", assemble(spec, runs))


if __name__ == "__main__":
    main()
