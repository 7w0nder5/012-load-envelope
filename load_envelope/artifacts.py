"""Bounded JSON file I/O shared by the analysis and evidence producers."""

import hashlib
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile

from .study import EvidenceError, require

LIMIT = 32 * 1024 * 1024


def unique_object(pairs):
    value = dict(pairs)
    require(len(pairs) == len(value), "duplicate JSON member")
    return value


def reject_constant(_):
    raise EvidenceError("non-JSON number")


def read_study(path):
    try:
        require(path.is_file(), "expected a regular study file")
        with path.open("rb") as file:
            data = file.read(LIMIT + 1)
        require(len(data) <= LIMIT, "study exceeds 32 MiB")
        raw = json.loads(data.decode("utf-8"), object_pairs_hook=unique_object, parse_constant=reject_constant)
    except EvidenceError:
        raise
    except (ValueError, OSError, RecursionError):
        raise EvidenceError("unreadable study or invalid UTF-8 JSON") from None
    return raw, hashlib.sha256(data).hexdigest()


def write_new_json(path, value):
    """Publish a complete file without ever replacing an existing directory entry.

    The destination filesystem must support hardlinks (e.g. NTFS, APFS, ext4).
    The scratch file lives beside the destination so the link crosses no volume.
    """
    data = (json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False) + "\n").encode("ascii")
    require(len(data) <= LIMIT, "output exceeds 32 MiB")
    scratch = None
    try:
        with NamedTemporaryFile(dir=path.parent, prefix=".load-envelope-", delete=False) as file:
            scratch = Path(file.name)
            file.write(data)
            file.flush()
            os.fsync(file.fileno())
        os.link(scratch, path)
    except FileExistsError:
        raise EvidenceError("output already exists") from None
    except OSError:
        raise EvidenceError("cannot publish file atomically on destination filesystem") from None
    finally:
        if scratch is not None:
            scratch.unlink(missing_ok=True)
