"""Paired lab contrast: one vs two slots, with equal context per slot."""

import argparse
from pathlib import Path
import random
import subprocess
from time import monotonic_ns

from examples.measure_independent import (MODEL_SHA256, RUNTIME_SHA256, SERVER_FLAGS, bind_environment,
                                          fresh_server, sha256_file)
from examples.measure_local import plan as mix_plan
from load_envelope.artifacts import write_new_json
from load_envelope.assemble import assemble
from load_envelope.llama_lab import capture, completion
from load_envelope.study import EvidenceError, require


def plan():
    spec = mix_plan()
    spec["design"].update(protocol="llama-b13506-slot-pair-v1", systems=["slot-1", "slot-2"],
                          rates_mrps=[8000], blocks=[f"pair-{i:02d}" for i in range(1, 9)],
                          min_attempts_per_stratum=32)
    return spec


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--runtime", type=Path, required=True)
    p.add_argument("--model", type=Path, required=True)
    p.add_argument("--port", type=int, required=True)
    p.add_argument("--device", required=True)
    p.add_argument("--output-dir", type=Path, required=True)
    args = p.parse_args(argv)
    if not 1024 <= args.port <= 65_520:
        p.error("base port must leave room for 16 sequential loopback ports")
    try:
        if sha256_file(args.runtime) != RUNTIME_SHA256 or sha256_file(args.model) != MODEL_SHA256:
            p.error("asset does not match pinned SHA-256")
    except OSError:
        p.error("could not read experiment assets")
    args.output_dir.mkdir()
    spec = plan()
    environment = bind_environment(spec, args.device, {"base_flags": SERVER_FLAGS, "port_base": args.port,
                                   "slot-1": {"slots": 1, "context": 1024}, "slot-2": {"slots": 2, "context": 2048}})
    write_new_json(args.output_dir / "plan.json", spec)
    write_new_json(args.output_dir / "environment.json", environment)
    runs = []
    serial = 0
    for i, block in enumerate(spec["design"]["blocks"], 1):
        order = [1, 2]
        random.Random(8174 + i).shuffle(order)
        for slots in order:
            port = args.port + serial
            serial += 1
            stem = f"{block}-slot-{slots}"
            try:
                with fresh_server(args.runtime.resolve(), args.model.resolve(), port, args.device,
                                  args.output_dir / f"{stem}.log", slots=slots):
                    for group in ("short", "long"):
                        require(completion(port, 15, monotonic_ns(), 0, group, 0)["status"] == "ok", "warmup failed")
                    run = capture(port, f"slot-{slots}", 8000, block, spec["design"]["protocol"],
                                  80, 5000, 6672 + i, 16, 10)
            except (EvidenceError, OSError, subprocess.SubprocessError):
                print(f"{stem}: no valid capture (see local log)", flush=True)
                continue
            runs.append(run)
            write_new_json(args.output_dir / f"{stem}.json", run)
            print(f"{stem}: {sum(row['status'] == 'error' for row in run['requests'])} errors / 80", flush=True)
    write_new_json(args.output_dir / "study.json", assemble(spec, runs))


if __name__ == "__main__":
    main()
