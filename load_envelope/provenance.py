"""Check a study against separately supplied, trusted experiment artifacts."""

import hashlib
import json
from pathlib import Path
import re

from .artifacts import read_study
from .study import EvidenceError, analyze, require, shape


def canonical_sha256(value):
    """Preserve array order and JSON types; ignore whitespace and member order."""
    try:
        data = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)
    except (ValueError, RecursionError):
        raise EvidenceError("invalid canonical JSON input") from None
    return hashlib.sha256(data.encode("ascii")).hexdigest()


def verify_environment(study, sidecar):
    """Return the binding scope, not a claim about the host or independent sampling."""
    require(study["schema_version"] == 2 and study["design"]["evidence"] == "measured",
            "environment verification requires a measured v2 study")
    fields = ("runtime_sha256 model_sha256 device runtime_release settings platform "
              "environment_sha256 protocol")
    bound = isinstance(sidecar, dict) and "design_sha256" in sidecar
    shape(sidecar, fields + (" design_sha256" if bound else ""), "environment")
    for field in ("runtime_sha256", "model_sha256"):
        require(isinstance(sidecar[field], str) and re.fullmatch("[0-9a-f]{64}", sidecar[field]),
                f"invalid environment {field}")
    require(all(isinstance(sidecar[k], str) and sidecar[k] for k in ("device", "runtime_release")),
            "invalid environment device or runtime release")
    require(isinstance(sidecar["platform"], dict) and isinstance(sidecar["settings"], dict),
            "invalid environment platform or settings")
    payload = {k: v for k, v in sidecar.items() if k not in ("protocol", "environment_sha256")}
    digest = canonical_sha256(payload)
    require(digest == sidecar["environment_sha256"], "environment digest mismatch")
    design = study["design"]
    require("env-" + digest == sidecar["protocol"] == design["protocol"],
            "environment does not match study protocol")
    if bound:
        design_hash = canonical_sha256({k: v for k, v in design.items() if k != "protocol"})
        require(design_hash == sidecar["design_sha256"], "environment design mismatch")
        return "environment_and_design"
    return "environment_only"


def add_study_arguments(parser):
    parser.add_argument("study", type=Path)
    parser.add_argument("--plan", type=Path, help="require the exact schema and design from a trusted plan")
    parser.add_argument("--environment", type=Path, help="verify the local lab environment sidecar")


def read_report(args):
    raw, digest = read_study(args.study)
    report = analyze(raw)
    sources = {"study_sha256": digest}
    if args.plan is not None:
        plan, plan_digest = read_study(args.plan)
        shape(plan, "schema_version design", "plan")
        declared = {key: raw[key] for key in ("schema_version", "design")}
        require(canonical_sha256(plan) == canonical_sha256(declared), "study does not match supplied plan")
        sources["plan_sha256"] = plan_digest
    if args.environment is not None:
        sidecar, file_digest = read_study(args.environment)
        sources["environment_binding"] = verify_environment(raw, sidecar)
        sources["environment_file_sha256"] = file_digest
    return report, sources
