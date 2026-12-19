"""Paired lab contrast: one vs two slots, with equal context per slot."""

import argparse
from pathlib import Path
import random
import subprocess
from time import monotonic_ns

import examples.measure_independent as measure_independent
from examples.measure_independent import (CONTEXT_PER_SLOT, MODEL_SHA256, RUNTIME_SHA256, SERVER_FLAGS,
                                          WARMUP, bind_environment, collector_protocol, finalize_study,
                                          fresh_server, sha256_file)
from examples.measure_local import plan as mix_plan
from load_envelope.artifacts import write_new_json
from load_envelope.llama_lab import capture, completion
from load_envelope.study import EvidenceError, require

SLOT_PROFILES = {"slot-1": 1, "slot-2": 2}
SLOT_CAPTURE = {"rate_mrps": 8000, "attempts": 80, "long_bps": 5000,
                "seed_base": 6672, "workers": 16, "timeout": 10}
SLOT_ORDERING = {"block_index_origin": 1, "arm_order": "seeded_shuffle",
                 "arm_order_seed_base": 8174,
                 "capture_seed_rule": "seed_base_plus_one_based_block_index"}


def experiment_settings(port):
    protocol = collector_protocol(
        "examples.measure_slots", __file__, WARMUP, SLOT_CAPTURE, SLOT_ORDERING)
    protocol["source"]["helper"] = {
        "name": "examples.measure_independent",
        "sha256": sha256_file(Path(measure_independent.__file__)),
    }
    return {
        "base_flags": SERVER_FLAGS,
        "port_base": port,
        "context_tokens_per_slot": CONTEXT_PER_SLOT,
        "slot_profiles": {name: {"slots": slots, "context": CONTEXT_PER_SLOT * slots}
                          for name, slots in SLOT_PROFILES.items()},
        "collector_protocol": protocol,
    }


def plan():
    spec = mix_plan()
    spec["design"].update(protocol="llama-b13506-slot-pair-v1", systems=list(SLOT_PROFILES),
                          rates_mrps=[SLOT_CAPTURE["rate_mrps"]],
                          blocks=[f"pair-{i:02d}" for i in range(1, 9)],
                          min_attempts_per_stratum=32)
    return spec


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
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
    environment = bind_environment(spec, args.device, experiment_settings(args.port))
    write_new_json(args.output_dir / "plan.json", spec)
    write_new_json(args.output_dir / "environment.json", environment)
    runs = []
    serial = 0
    for block_index, block in enumerate(spec["design"]["blocks"], SLOT_ORDERING["block_index_origin"]):
        order = list(SLOT_PROFILES)
        random.Random(SLOT_ORDERING["arm_order_seed_base"] + block_index).shuffle(order)
        for system in order:
            slots = SLOT_PROFILES[system]
            port = args.port + serial
            serial += 1
            stem = f"{block}-slot-{slots}"
            try:
                with fresh_server(args.runtime.resolve(), args.model.resolve(), port, args.device,
                                  args.output_dir / f"{stem}.log", slots=slots):
                    for group in WARMUP["strata"]:
                        for attempt in range(WARMUP["attempts_per_stratum"]):
                            require(completion(port, WARMUP["timeout"], monotonic_ns(), 0, group, attempt)
                                    ["status"] == "ok", "warmup failed")
                    run = capture(port, system, SLOT_CAPTURE["rate_mrps"], block,
                                  spec["design"]["protocol"], SLOT_CAPTURE["attempts"],
                                  SLOT_CAPTURE["long_bps"], SLOT_CAPTURE["seed_base"] + block_index,
                                  SLOT_CAPTURE["workers"], SLOT_CAPTURE["timeout"])
            except (EvidenceError, OSError, subprocess.SubprocessError):
                print(f"{stem}: no valid capture (see local log)", flush=True)
                continue
            runs.append(run)
            write_new_json(args.output_dir / f"{stem}.json", run)
            print(f"{stem}: {sum(row['status'] == 'error' for row in run['requests'])} errors / "
                  f"{SLOT_CAPTURE['attempts']}", flush=True)
    return finalize_study(args.output_dir, spec, runs)


if __name__ == "__main__":
    raise SystemExit(main())
