"""Reproduce one passing, failing and inconclusive measured gate."""

import csv
import io
import json
from pathlib import Path
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[1]
COMMON = ["--format", "decision"]
CASES = (
    ("observed-pass", 0, "pass", [
        "data/local/fresh-bound-study.json",
        "--plan", "data/local/fresh-bound-plan.json",
        "--environment", "data/local/fresh-bound-environment.json",
        "--gate-system", "fresh-gpu", "--gate-rate-mrps", "4000",
    ]),
    ("observed-fail", 1, "fail", [
        "data/local/slots-study.json",
        "--gate-system", "slot-2", "--gate-rate-mrps", "8000",
    ]),
    ("reliability-inconclusive", 2, "inconclusive", [
        "data/local/slots-bound-study.json",
        "--plan", "data/local/slots-bound-plan.json",
        "--environment", "data/local/slots-bound-environment.json",
        "--gate-system", "slot-2", "--gate-rate-mrps", "8000",
        "--block-reliability-bps", "9000", "--assume-independent-repeats",
    ]),
)


def run():
    rows = []
    for label, expected_code, expected_status, arguments in CASES:
        result = subprocess.run(
            [sys.executable, "-m", "load_envelope", *arguments, *COMMON],
            cwd=ROOT, capture_output=True, text=True, timeout=30,
        )
        if result.returncode != expected_code or result.stderr:
            raise RuntimeError(f"{label}: unexpected process result")
        report = json.loads(result.stdout)
        gate = report["gate"]
        if gate["status"] != expected_status:
            raise RuntimeError(f"{label}: unexpected gate status")
        blocker = gate["blocker"] or {}
        rows.append((label, gate["status"], result.returncode,
                     blocker.get("layer", ""), blocker.get("rate_mrps", "")))
    return rows


def main():
    output = io.StringIO(newline="")
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow(("scenario", "status", "exit_code", "blocker_layer", "blocker_rate_mrps"))
    writer.writerows(run())
    sys.stdout.write(output.getvalue())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
