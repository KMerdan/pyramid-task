"""Explicit coverage collection. Publish only validated aggregates and content digests."""
from __future__ import annotations

import hashlib
from pathlib import Path
import stat
import subprocess
import tempfile

from pyramid_coverage_inputs import candidate, changed_lines
from pyramid_coverage_io import WRITER, coverage_status
from pyramid_coverage_planning import check_coverage_decision
from pyramid_coverage_reports import junit_counts, line_counts, result_reason
from pyramid_errors import PyramidError
from pyramid_files import project_lock, utc_now
from pyramid_publication import compile_project
from pyramid_state import canonical_sha256, check_expected_version, require_active
from pyramid_storage import commit_event, load_project


def _output(path, record, field):
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > 32 * 1024 * 1024:
        raise ValueError("Expected a fresh regular report of at most 32 MiB")
    raw = path.read_bytes()
    record[field] = hashlib.sha256(raw).hexdigest()
    return raw


def _run(root, gate, inputs, sources, changes):
    record = dict(schema=WRITER, observed_at=utc_now(), policy_sha256=canonical_sha256(gate),
                  base=gate.get("base"), inputs_sha256=inputs, command_exit=None, tests=None,
                  junit_sha256=None, report_sha256=None, project_total=None, covered=None, total=None)
    with tempfile.TemporaryDirectory(prefix="pyramid-coverage-") as folder:
        report, junit = Path(folder) / "coverage", Path(folder) / "junit.xml"
        argv = [arg.replace("{report}", str(report)).replace("{junit}", str(junit))
                for arg in gate["command"]]
        try:
            record["command_exit"] = subprocess.run(argv, cwd=root, stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=1800).returncode
        except (OSError, subprocess.TimeoutExpired):
            pass
        try:
            record["tests"] = junit_counts(_output(junit, record, "junit_sha256"))
        except (OSError, ValueError, RecursionError):
            pass
        try:
            raw = _output(report, record, "report_sha256")
            record.update(line_counts(raw, gate, root.as_posix(),
                                      {name: len(lines) for name, lines in sources.items()}, changes))
        except (OSError, ValueError, RecursionError):
            pass
    record["reason"] = result_reason(gate, record)
    return record


def collect(project, actor, expected):
    paths, plan, state = load_project(project)
    root = paths["root"]
    require_active(state, "collect coverage")
    check_expected_version(plan, state, expected)
    gate = plan.get("coverage_gate")
    if not isinstance(gate, dict):
        raise PyramidError("An approved plan coverage_gate is required to collect evidence")
    check_coverage_decision(root, plan)
    try:
        inputs, sources = candidate(root, gate, capture=True)
        changes = changed_lines(root, gate["base"], sources) if gate.get("base") else None
        # Do not hold the project lock while executing arbitrary approved tests.
        # A change of context rejects publication, including concurrent collection.
        record = _run(root, gate, inputs, sources, changes)
        with project_lock(paths):
            paths, latest, current = load_project(root)
            if latest != plan or current != state:
                raise PyramidError("The plan or state changed during coverage collection. Collect again.")
            if candidate(root, gate)[0] != inputs:
                record["reason"] = "stale"
            event = commit_event(paths, current, actor=actor, event_type="coverage.collected", node=None,
                                 before=None, after=None, payload={"coverage_evidence": record})
            result = coverage_status(paths, latest, current)
    except (OSError, ValueError, RecursionError) as exc:
        raise PyramidError("Could not read or publish coverage evidence") from exc
    compile_project(root)
    return dict(result, graph_version=current["graph_version"], event=event)
