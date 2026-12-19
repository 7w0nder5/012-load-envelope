"""Emit a deterministic synthetic experiment. No GPU was benchmarked."""

import argparse
import json
from pathlib import Path
import sys


def study():
    protocol = "fixed-arrivals-token-clock-v1"
    blocks = ["repeat-a", "repeat-b", "repeat-c"]
    rates = [1000, 2000, 4000]
    systems = ["edge", "steady"]
    common = dict(max_ttft_ms=250, max_e2e_ms=1800, max_tpot_ms=60, min_output_tokens=8)
    strata = {key: dict(common, min_share_bps=2000, max_share_bps=8000) for key in ("short", "long")}
    design = dict(model="synthetic-model", workload="interactive-and-long", protocol=protocol,
                  evidence="synthetic", systems=systems, rates_mrps=rates, blocks=blocks,
                  arrival_tolerance_bps=0, min_attempts_per_stratum=20, target_pass_bps=9000, strata=strata)
    runs = []
    for system in systems:
        for rate in rates:
            for block in blocks:
                if (system, rate, block) == ("steady", 4000, "repeat-c"):
                    continue
                requests = []
                for stratum in strata:
                    for i in range(20):
                        row = dict(id=f"{stratum}-{i}", stratum=stratum, status="ok",
                                   ttft_ms=120, e2e_ms=650, output_tokens=16)
                        if (system, rate, block, stratum) == ("edge", 2000, "repeat-b", "long") and i < 4:
                            row.update(status="error", ttft_ms=None, e2e_ms=None, output_tokens=None)
                        requests.append(row)
                runs.append(dict(system=system, rate_mrps=rate, block=block, protocol=protocol,
                                 window_ms=40_000_000 // rate, scheduled_attempts=len(requests), requests=requests))
    return dict(schema_version=1, design=design, runs=runs)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    data = (json.dumps(study(), sort_keys=True) + "\n").encode("ascii")
    if args.output is None:
        sys.stdout.buffer.write(data)
    else:
        try:
            with args.output.open("xb") as file:
                file.write(data)
        except OSError:
            parser.error("cannot create output file; use a new writable path")
