"""Fresh-process repeat experiment against an explicit local llama.cpp binary."""

import argparse
from contextlib import contextmanager
from http.client import HTTPConnection, HTTPException
import hashlib
import json
import os
from pathlib import Path
import platform
import secrets
import socket
import subprocess
from time import monotonic, monotonic_ns, sleep

import load_envelope.llama_lab as llama_lab
from examples.measure_local import plan as exploratory_plan
from load_envelope.artifacts import write_new_json
from load_envelope.assemble import assemble
from load_envelope.llama_lab import capture, completion
from load_envelope.provenance import canonical_sha256
from load_envelope.study import EvidenceError, require

RUNTIME_SHA256 = "008f76ef0cc5ca9b551600e67b28770c2923ac4b1d68009cc00285c5576bd871"
MODEL_SHA256 = "2e8040ceae7815abe0dcb3540b9995eaa1fa0d2ca9e797d0a635ae4433c68c2d"
CONTEXT_PER_SLOT = 1024
SERVER_FLAGS = ["--n-gpu-layers", "99", "--parallel", "2", "--ctx-size", str(2 * CONTEXT_PER_SLOT),
                "--threads", "4", "--cache-ram", "0", "--no-webui"]
WARMUP = {"strata": list(llama_lab.PROMPTS), "attempts_per_stratum": 1, "timeout": 15}
FRESH_CAPTURE = {"rate_mrps": 4000, "attempts": 40, "long_bps": 5000,
                 "seed_base": 9301, "workers": 16, "timeout": 10}
FRESH_ORDERING = {"block_order": "design_order", "block_index_origin": 1,
                  "capture_seed_rule": "seed_base_plus_one_based_block_index"}


def sha256_file(path):
    digest = hashlib.sha256()
    with path.open("rb") as file:
        for chunk in iter(lambda: file.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def collector_protocol(runner_name, runner_path, warmup, capture_settings, ordering):
    """Describe the exact local collector inputs without archiving prompt text."""
    prompts = {key: {"sha256": hashlib.sha256(prompt.encode("utf-8")).hexdigest(),
                     "n_predict": limit}
               for key, (prompt, limit) in sorted(llama_lab.PROMPTS.items())}
    return {
        "source": {
            "collector": {"name": "load_envelope.llama_lab",
                          "sha256": sha256_file(Path(llama_lab.__file__))},
            "runner": {"name": runner_name, "sha256": sha256_file(Path(runner_path))},
        },
        "request_body": dict(llama_lab.BODY),
        "prompts": prompts,
        "warmup": warmup,
        "capture": capture_settings,
        "ordering": ordering,
    }


def experiment_settings(port):
    return {
        "server_flags": SERVER_FLAGS,
        "port_base": port,
        "collector_protocol": collector_protocol(
            "examples.measure_independent", __file__, WARMUP, FRESH_CAPTURE, FRESH_ORDERING),
    }


def plan():
    spec = exploratory_plan()
    spec["design"].update(protocol="llama-b13506-fresh-process-v1", systems=["fresh-gpu"],
                          rates_mrps=[FRESH_CAPTURE["rate_mrps"]],
                          blocks=[f"fresh-{i:02d}" for i in range(1, 41)],
                          min_attempts_per_stratum=20)
    return spec


def bind_environment(spec, device, settings):
    design = {key: value for key, value in spec["design"].items() if key != "protocol"}
    environment = {"runtime_sha256": RUNTIME_SHA256, "model_sha256": MODEL_SHA256,
                   "device": device, "runtime_release": "b13506", "settings": settings,
                   "design_sha256": canonical_sha256(design),
                   "platform": {"os": platform.system(), "release": platform.release(),
                                "machine": platform.machine(), "python": platform.python_version()}}
    digest = canonical_sha256(environment)
    spec["design"]["protocol"] = "env-" + digest
    return {**environment, "environment_sha256": digest, "protocol": spec["design"]["protocol"]}


def finalize_study(output_dir, spec, runs):
    """Always preserve the assembled evidence, but fail a partial declared grid."""
    write_new_json(output_dir / "study.json", assemble(spec, runs))
    design = spec["design"]
    expected = len(design["blocks"]) * len(design["systems"]) * len(design["rates_mrps"])
    return 0 if len(runs) == expected else 2


def healthy(port):
    conn = HTTPConnection("127.0.0.1", port, timeout=1)
    try:
        conn.request("GET", "/health")
        response = conn.getresponse()
        return response.status == 200 and json.loads(response.read(4096)).get("status") == "ok"
    except (OSError, ValueError, HTTPException, AttributeError):
        return False
    finally:
        conn.close()


@contextmanager
def fresh_server(runtime, model, port, device, log, *, slots=2):
    require(slots in (1, 2), "local lab supports one or two slots")
    # Check that this experiment will not use an unrelated listener.
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        if os.name == "nt":
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        probe.bind(("127.0.0.1", port))
    key = secrets.token_urlsafe(32)
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("LLAMA_ARG_")}
    env["LLAMA_API_KEY"] = key
    before = os.environ.get("LOAD_ENVELOPE_LAB_KEY")
    with log.open("xb") as file:
        flags = SERVER_FLAGS.copy()
        flags[flags.index("--parallel") + 1] = str(slots)
        flags[flags.index("--ctx-size") + 1] = str(CONTEXT_PER_SLOT * slots)
        args = [str(runtime), "--model", str(model), "--host", "127.0.0.1", "--port", str(port),
                "--device", device, *flags]
        process = subprocess.Popen(args, cwd=runtime.parent, env=env, stdout=file, stderr=subprocess.STDOUT,
                                   creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
        try:
            deadline = monotonic() + 45
            while not healthy(port):
                require(process.poll() is None, "fresh runtime exited during initialization")
                require(monotonic() < deadline, "fresh runtime did not become ready")
                sleep(0.25)
            require(process.poll() is None, "fresh runtime is not running")
            os.environ["LOAD_ENVELOPE_LAB_KEY"] = key
            yield
        finally:
            if before is None:
                os.environ.pop("LOAD_ENVELOPE_LAB_KEY", None)
            else:
                os.environ["LOAD_ENVELOPE_LAB_KEY"] = before
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=8)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=8)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--runtime", type=Path, required=True)
    parser.add_argument("--model", type=Path, required=True)
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--device", required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args(argv)
    if not 1024 <= args.port <= 65_535 - 39:
        parser.error("base port must leave space for 40 sequential loopback ports")
    if not args.runtime.is_file() or not args.model.is_file():
        parser.error("runtime and model must be readable local files")
    try:
        if sha256_file(args.runtime) != RUNTIME_SHA256 or sha256_file(args.model) != MODEL_SHA256:
            parser.error("asset does not match the pinned experiment runtime/model SHA-256")
    except OSError:
        parser.error("could not read experiment assets")
    args.output_dir.mkdir()
    spec = plan()
    environment = bind_environment(spec, args.device, experiment_settings(args.port))
    write_new_json(args.output_dir / "plan.json", spec)
    write_new_json(args.output_dir / "environment.json", environment)
    protocol = spec["design"]["protocol"]
    capture_settings = FRESH_CAPTURE
    runs = []
    for block_index, block in enumerate(spec["design"]["blocks"], FRESH_ORDERING["block_index_origin"]):
        port = args.port + block_index - FRESH_ORDERING["block_index_origin"]
        try:
            with fresh_server(args.runtime.resolve(), args.model.resolve(), port, args.device,
                              args.output_dir / f"{block}.log"):
                for key in WARMUP["strata"]:
                    for attempt in range(WARMUP["attempts_per_stratum"]):
                        require(completion(port, WARMUP["timeout"], monotonic_ns(), 0, key, attempt)
                                ["status"] == "ok", "warmup failed")
                run = capture(port, spec["design"]["systems"][0], capture_settings["rate_mrps"],
                              block, protocol, capture_settings["attempts"], capture_settings["long_bps"],
                              capture_settings["seed_base"] + block_index, capture_settings["workers"],
                              capture_settings["timeout"])
        except (EvidenceError, OSError, subprocess.SubprocessError):
            print(f"{block}: no valid capture (see local log)", flush=True)
            continue
        write_new_json(args.output_dir / f"{block}.json", run)
        runs.append(run)
        print(f"{block}: {sum(row['status'] == 'error' for row in run['requests'])} errors / "
              f"{capture_settings['attempts']}", flush=True)
    return finalize_study(args.output_dir, spec, runs)


if __name__ == "__main__":
    raise SystemExit(main())
