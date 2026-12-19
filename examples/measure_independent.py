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

from examples.measure_local import plan as exploratory_plan
from load_envelope.artifacts import write_new_json
from load_envelope.assemble import assemble
from load_envelope.llama_lab import capture, completion
from load_envelope.study import EvidenceError, require

RUNTIME_SHA256 = "008f76ef0cc5ca9b551600e67b28770c2923ac4b1d68009cc00285c5576bd871"
MODEL_SHA256 = "2e8040ceae7815abe0dcb3540b9995eaa1fa0d2ca9e797d0a635ae4433c68c2d"
SERVER_FLAGS = ["--n-gpu-layers", "99", "--parallel", "2", "--ctx-size", "2048",
                "--threads", "4", "--cache-ram", "0", "--no-webui"]


def sha256_file(path):
    digest = hashlib.sha256()
    with path.open("rb") as file:
        for chunk in iter(lambda: file.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def plan():
    spec = exploratory_plan()
    spec["design"].update(protocol="llama-b13506-fresh-process-v1", systems=["fresh-gpu"],
                          rates_mrps=[4000], blocks=[f"fresh-{i:02d}" for i in range(1, 41)],
                          min_attempts_per_stratum=20)
    return spec


def bind_environment(spec, device, settings):
    environment = {"runtime_sha256": RUNTIME_SHA256, "model_sha256": MODEL_SHA256,
                   "device": device, "runtime_release": "b13506", "settings": settings,
                   "platform": {"os": platform.system(), "release": platform.release(),
                                "machine": platform.machine(), "python": platform.python_version()}}
    digest = hashlib.sha256(json.dumps(environment, sort_keys=True, separators=(",", ":")).encode("ascii")).hexdigest()
    spec["design"]["protocol"] = "env-" + digest
    return {**environment, "environment_sha256": digest, "protocol": spec["design"]["protocol"]}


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
        flags[flags.index("--ctx-size") + 1] = str(1024 * slots)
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
    parser = argparse.ArgumentParser(description=__doc__)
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
    environment = bind_environment(spec, args.device, {"server_flags": SERVER_FLAGS, "port_base": args.port})
    write_new_json(args.output_dir / "plan.json", spec)
    write_new_json(args.output_dir / "environment.json", environment)
    protocol = spec["design"]["protocol"]
    runs = []
    for seed, block in enumerate(spec["design"]["blocks"], 1):
        port = args.port + seed - 1
        try:
            with fresh_server(args.runtime.resolve(), args.model.resolve(), port, args.device,
                              args.output_dir / f"{block}.log"):
                for key in ("short", "long"):
                    require(completion(port, 15, monotonic_ns(), 0, key, 0)["status"] == "ok", "warmup failed")
                run = capture(port, "fresh-gpu", 4000, block, protocol, 40, 5000, seed + 9301, 16, 10)
        except (EvidenceError, OSError, subprocess.SubprocessError):
            print(f"{block}: no valid capture (see local log)", flush=True)
            continue
        write_new_json(args.output_dir / f"{block}.json", run)
        runs.append(run)
        print(f"{block}: {sum(row['status'] == 'error' for row in run['requests'])} errors / 40", flush=True)
    write_new_json(args.output_dir / "study.json", assemble(spec, runs))


if __name__ == "__main__":
    main()
