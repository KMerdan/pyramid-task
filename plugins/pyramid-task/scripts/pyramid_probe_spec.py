"""Pure execution contract for the Python unittest probe adapter."""
from __future__ import annotations

import re
from pathlib import PurePosixPath

ADAPTER = "python-unittest-v1"
TARGET = re.compile(r"(?:[A-Za-z_][A-Za-z0-9_]*\.){2,}test[A-Za-z0-9_]*")
SHA = re.compile(r"[0-9a-f]{64}")


def _input(name):
    if (not isinstance(name, str) or not 1 <= len(name) <= 512
            or any(c in name for c in "\x00*?[]\\:") or not name.isprintable()):
        return False
    path = PurePosixPath(name)
    parts = path.as_posix().casefold().split("/")
    return (not path.is_absolute() and name == path.as_posix()
            and not {".", "..", ".git", ".pyramid", "__pycache__"}.intersection(parts)
            and not name.casefold().endswith((".pyc", ".pyo"))
            and ("docs", "tasks") not in zip(parts, parts[1:]))


def probe_errors(probe):
    """Require exact cases, bounded explicit inputs and locked test source."""
    if not isinstance(probe, dict) or set(probe) != {"adapter", "targets", "inputs", "protected"}:
        return ["probe requires exactly adapter, targets, inputs and protected"]
    if probe["adapter"] != ADAPTER:
        return [f"probe.adapter must be {ADAPTER}"]
    targets, inputs, protected = probe["targets"], probe["inputs"], probe["protected"]
    if (not isinstance(targets, list) or not 1 <= len(targets) <= 64
            or not all(isinstance(t, str) and len(t) <= 512 and TARGET.fullmatch(t) for t in targets)
            or len(set(targets)) != len(targets)):
        return ["probe.targets must name 1–64 distinct module.Case.test_method IDs"]
    if (not isinstance(inputs, list) or not 1 <= len(inputs) <= 256 or not all(map(_input, inputs))
            or len(set(i.casefold() for i in inputs)) != len(inputs)):
        return ["probe.inputs must name 1–256 distinct project files without globs or traversal"]
    if (not isinstance(protected, dict) or not protected or not set(protected).issubset(inputs)
            or not all(isinstance(v, str) and SHA.fullmatch(v) for v in protected.values())):
        return ["probe.protected must pin input files to lowercase SHA-256 digests"]
    for t in targets:
        source = t.rsplit(".", 2)[0].replace(".", "/") + ".py"
        if source not in protected:
            return [f"probe.protected must pin the test source {source}"]
    return []
