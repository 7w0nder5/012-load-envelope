"""Bounded open-loop capture for a local llama.cpp native completion server."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection, HTTPException
import json
import os
from pathlib import Path
import random
import sys
from time import monotonic_ns, sleep
from uuid import uuid4

from .study import EvidenceError, integer, name, require
from .artifacts import write_new_json

BODY = {"stream": True, "return_tokens": True, "cache_prompt": False,
        "ignore_eos": True, "temperature": 0}
PROMPTS = {"short": ("Continue this sentence: The sky is", 16),
           "long": ("Read the following weather report and continue it. " +
                    "The weather station records wind direction, pressure and temperature every hour. " * 12, 96)}
MS = 1_000_000


def stream_result(response, started, requested_tokens, timeout):
    require(response.status == 200 and response.getheader("Content-Type", "").split(";", 1)[0]
            == "text/event-stream", "expected a successful llama.cpp SSE response")
    first = None
    seen = 0
    deadline = started + timeout * 1_000 * MS
    for _ in range(4096):
        line = response.readline(65_537)
        now = monotonic_ns()
        require(line and len(line) <= 65_536 and now <= deadline, "incomplete or oversized stream")
        if line in (b"\n", b"\r\n") or line.startswith(b":"):
            continue
        require(line.startswith(b"data: ") and line.endswith(b"\n"), "unexpected native SSE framing")
        frame = json.loads(line[6:])
        require(isinstance(frame, dict) and type(frame.get("stop")) is bool
                and isinstance(frame.get("tokens"), list), "invalid native stream frame")
        tokens = frame["tokens"]
        require(all(type(token) is int and token >= 0 for token in tokens), "invalid output token IDs")
        if tokens:
            if first is None:
                first = now
            seen += len(tokens)
            require(seen <= requested_tokens, "output exceeds requested token budget")
        if frame["stop"]:
            count = frame.get("tokens_predicted")
            require(first is not None and type(count) is int and count == seen
                    and frame.get("truncated") is False, "incomplete output token accounting")
            return ((first - started + MS - 1) // MS, (now - started + MS - 1) // MS, count)
    raise EvidenceError("SSE frame limit exceeded")


def completion(port, timeout, epoch, arrival, stratum, index):
    prompt, limit = PROMPTS[stratum]
    row = dict(id=f"r{index:05d}", stratum=stratum, status="error", ttft_ms=None,
               e2e_ms=None, output_tokens=None, arrival_offset_ms=arrival, dispatch_offset_ms=None)
    conn = HTTPConnection("127.0.0.1", port, timeout=timeout)
    headers = {"Content-Type": "application/json", "Connection": "close"}
    token = os.environ.get("LOAD_ENVELOPE_LAB_KEY")
    if token:
        headers["Authorization"] = "Bearer " + token
    payload = json.dumps({**BODY, "prompt": prompt, "n_predict": limit}).encode("ascii")
    try:
        conn.connect()
        start = monotonic_ns()
        row["dispatch_offset_ms"] = (start - epoch) // MS
        conn.request("POST", "/completion", payload, headers)
        response = conn.getresponse()
        ttft, e2e, count = stream_result(response, start, limit, timeout)
        row.update(status="ok", ttft_ms=ttft, e2e_ms=e2e, output_tokens=count)
    except (OSError, HTTPException, ValueError):
        pass  # Failure remains an offered attempt; no retries, text, or secret reaches the artifact.
    finally:
        conn.close()
    return row


def capture(port, system, rate_mrps, block, protocol, attempts, long_bps, seed, workers, timeout):
    integer(port, 1024, 65_535, "port")
    integer(rate_mrps, 1000, 30_000, "rate_mrps")
    integer(attempts, 2, 1000, "attempts")
    integer(long_bps, 1, 9999, "long_bps")
    integer(workers, 1, 16, "workers")
    integer(timeout, 1, 30, "timeout")
    for key, value in (("system", system), ("block", block), ("protocol", protocol)):
        name(value, key)
    window = (attempts * 1_000_000 + rate_mrps - 1) // rate_mrps
    require(window <= 600_000, "lab window exceeds ten minutes")
    long_count = attempts * long_bps // 10_000
    require(0 < long_count < attempts, "lab needs both offered classes")
    classes = ["long"] * long_count + ["short"] * (attempts - long_count)
    random.Random(seed).shuffle(classes)
    active = set()
    submitted = []
    rows = []
    epoch = monotonic_ns()
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for index, group in enumerate(classes):
            offset_ns = index * 1_000_000_000_000 // rate_mrps
            remaining = epoch + offset_ns - monotonic_ns()
            if remaining > 0:
                sleep(remaining / 1_000_000_000)
            active = {future for future in active if not future.done()}
            arrival = offset_ns // MS
            if len(active) >= workers:
                rows.append(dict(id=f"r{index:05d}", stratum=group, status="error", ttft_ms=None,
                                 e2e_ms=None, output_tokens=None, arrival_offset_ms=arrival,
                                 dispatch_offset_ms=None))
            else:
                future = pool.submit(completion, port, timeout, epoch, arrival, group, index)
                active.add(future)
                submitted.append(future)
        rows.extend(future.result() for future in submitted)
    return dict(system=system, rate_mrps=rate_mrps, block=block, protocol=protocol,
                capture_id=uuid4().hex, window_ms=window, scheduled_attempts=attempts,
                requests=sorted(rows, key=lambda row: row["id"]))


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    for key in ("system", "block", "protocol"):
        p.add_argument(f"--{key}", required=True)
    for key, default in (("port", None), ("rate-mrps", None), ("attempts", 100),
                         ("long-bps", 5000), ("seed", 1), ("workers", 16), ("timeout", 10)):
        p.add_argument(f"--{key}", required=default is None, default=default, type=int)
    p.add_argument("--output", required=True, type=Path)
    args = vars(p.parse_args(argv))
    output = args.pop("output")
    try:
        require(not output.exists(), "output already exists")
        run = capture(**args)
        write_new_json(output, run)
    except (EvidenceError, OSError) as exc:
        p.error(str(exc) if isinstance(exc, EvidenceError) else "capture output is not writable")


if __name__ == "__main__":
    main()
