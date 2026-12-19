"""Offline adapter for nine pinned, externally measured vLLM research artifacts.

Raw inputs are deliberately not redistributed. The observed client start
clock cannot supply the planned arrivals required by study schema v2.
"""

import argparse
from decimal import Decimal, ROUND_CEILING
import gzip
import hashlib
import io
import json
from pathlib import Path
import sys

from load_envelope.artifacts import reject_constant, unique_object, write_new_json
from load_envelope.assemble import assemble
from load_envelope.study import EvidenceError, integer, name, require, shape

REVISION = "67423e7f806ddb5631558ff4ee2a7d7f79c0668d"
RATES = {"24.02": 24020, "26.20": 26200, "28.39": 28390}
# SHA-256 of the pinned compressed Git blobs, not the upstream pre-normalization exports.
HASHES = {
    (1, "24.02"): "82a53c66598eeb1a10b71352001ff42bc2c90910a25f30148a0fb10c9f96ba25",
    (1, "26.20"): "e65decf89fe8776676c010a69080df3f29aa0b5754915ffe8cdf5afe7584d4e3",
    (1, "28.39"): "c6e97c8f443b38201a3a62f07a77f24cb335b42e0868090a6c351cb5831dd1de",
    (2, "24.02"): "b5e2c55bcdbdb9f867af4e20467289db1d5f1840fdea6e7f70c1c0997362eb19",
    (2, "26.20"): "c90218c47521b3bc3bf1eeb73cecd6462b971d5778e8a2094d711607ab7e8f0c",
    (2, "28.39"): "77c72bb65fcd43f6b7c00cc565fb58a79ce33fbc7f9ec332937f762c2552e321",
    (3, "24.02"): "41374c1ce3b026d5caf8ad2f7c5a79a17edc8eb62230300e22c6dc3fab075ad9",
    (3, "26.20"): "8a7376235e55829c658a6d43f48d6139863739690c195a9a089778ac6d1e7034",
    (3, "28.39"): "f8dd9826e82772d975bc6d31bd917ad0581a6521dd8eee7c8a51401762aaf16e",
}
LIMIT_COMPRESSED = 512 * 1024
LIMIT_PLAIN = 4 * 1024 * 1024


def seconds(value, where):
    require(type(value) is int or isinstance(value, Decimal), f"{where}: expected decimal seconds")
    require(0 <= value <= 86400, f"{where}: seconds out of range")
    return Decimal(value)


def decode(data, digest):
    require(len(data) <= LIMIT_COMPRESSED and hashlib.sha256(data).hexdigest() == digest,
            "public artifact does not match the pinned digest")
    with gzip.GzipFile(fileobj=io.BytesIO(data)) as f:
        plain = f.read(LIMIT_PLAIN + 1)
    require(len(plain) <= LIMIT_PLAIN, "public artifact exceeds decompression limit")
    rows = []
    ids = set()
    for line in plain.decode("utf-8").splitlines():
        raw = json.loads(line, object_pairs_hook=unique_object, parse_float=Decimal,
                         parse_constant=reject_constant)
        shape(raw, "request_id offered_at_s outcome ttft_s e2e_s output_tokens input_tokens", "public row")
        request_id = name(raw["request_id"], "request_id")
        require(request_id not in ids, "duplicate source request ID")
        ids.add(request_id)
        start = seconds(raw["offered_at_s"], "offered_at_s")
        outcome = raw["outcome"]
        require(outcome in ("ok", "error", "rejected_429", "timeout"), "unknown source outcome")
        if not 60 <= start < 300:
            continue
        row = dict(id=request_id, stratum="fixed", status="error", ttft_ms=None, e2e_ms=None, output_tokens=None)
        observed_inputs = raw["input_tokens"]
        if outcome != "ok":
            require(observed_inputs is None or (type(observed_inputs) is int and observed_inputs in (0, 108)),
                    "failed source row contradicts the pinned offered workload")
        if outcome == "ok":
            require(type(observed_inputs) is int and observed_inputs == 108,
                    "successful source row does not match pinned input-token stratum")
            ttft, e2e = (seconds(raw[key], key) for key in ("ttft_s", "e2e_s"))
            require(ttft <= e2e, "source TTFT exceeds E2E")
            millis = lambda x: int((x * 1000).to_integral_value(rounding=ROUND_CEILING))
            row.update(status="ok", ttft_ms=millis(ttft), e2e_ms=millis(e2e),
                       output_tokens=integer(raw["output_tokens"], 1, 10_000_000, "output_tokens"))
        rows.append(row)
    return rows


def build(directory):
    protocol = "public-vllm-client-start-window-v1"
    plan = {"schema_version": 1, "design": dict(
        model="Qwen3-8B-FP8", workload="source-108-inputs-132-budget", protocol=protocol, evidence="measured",
        systems=["source-fp8"], rates_mrps=list(RATES.values()), blocks=["seed-1", "seed-2", "seed-3"],
        arrival_tolerance_bps=200, min_attempts_per_stratum=1000, target_pass_bps=9500,
        strata={"fixed": dict(min_share_bps=10_000, max_share_bps=10_000, max_ttft_ms=1000,
                              max_e2e_ms=10_000, max_tpot_ms=50, min_output_tokens=2)})}
    runs = []
    for (seed, rate), digest in HASHES.items():
        file = directory / f"seed-{seed}-{rate}.jsonl.gz"
        with file.open("rb") as stream:
            data = stream.read(LIMIT_COMPRESSED + 1)
        rows = decode(data, digest)
        runs.append(dict(system="source-fp8", rate_mrps=RATES[rate], block=f"seed-{seed}", protocol=protocol,
                         window_ms=240_000, scheduled_attempts=len(rows), requests=rows))
    return assemble(plan, runs)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input-dir", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        data = build(args.input_dir)
        write_new_json(args.output, data)
    except (ValueError, OSError, EOFError, RecursionError) as exc:
        detail = str(exc) if isinstance(exc, EvidenceError) else "invalid/unreadable source or output exists"
        print(f"public_vllm: {detail}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
