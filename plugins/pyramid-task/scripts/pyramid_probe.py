"""Explicitly approved, host-captured unittest evidence outside project storage.

The adapter runs only on the exact staged inputs. The process and its OS user
are trusted. A private directory separates reports from worker submissions.
This is not isolation from malicious code with the same OS permissions.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from pathlib import Path
import secrets
import stat
import subprocess
import sys
import tempfile

from pyramid_errors import PyramidError
from pyramid_files import history_read, project_lock, project_paths
from pyramid_graph import AUDIT_BLOCKING, EXECUTABLE_KINDS, edges_from, edges_to, node_map
from pyramid_probe_spec import probe_errors, reused_producers
from pyramid_state import require_active
from pyramid_storage import implementation_frontier, load_project
from pyramid_verification import contracts, digest

WORKER = Path(__file__).with_name("pyramid_probe_worker.py")
MAX_INPUTS = 32 * 1024 * 1024
MAX_OUTPUT = 128 * 1024
MAX_ARCHIVE = 4 * 1024 * 1024
TIMEOUT = 60
OPTIONS = ("-I", "-B", "-S")


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _snapshot(root, spec):
    errors = probe_errors(spec)
    if errors:
        raise PyramidError(errors[0])
    contents, total = {}, 0
    for name in spec["inputs"]:
        path = root / name
        if path.resolve(strict=True) != path or not stat.S_ISREG(path.lstat().st_mode):
            raise PyramidError(f"Require a regular, non-redirected probe input: {name}")
        with path.open("rb") as stream:
            data = stream.read(MAX_INPUTS - total + 1)
        total += len(data)
        if total > MAX_INPUTS:
            raise PyramidError("Probe inputs exceed 32 MiB")
        if name in spec["protected"] and spec["protected"][name] != _sha(data):
            raise PyramidError(f"Protected probe source changed: {name}. Review the plan before approval.")
        contents[name] = data
    return contents


def _store(root, slot, *, create=False, archive=False):
    xdg = os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state"
    base = Path(os.environ.get("PYRAMID_PROBE_DIR", Path(xdg) / "pyramid-task/probes-v1"))
    if not base.is_absolute() or base.is_symlink() or base.resolve().is_relative_to(root):
        raise PyramidError("Use a private absolute probe directory outside the project")
    folders = (base, base / "proofs") if archive else (base,)
    for folder in folders:
        if create:
            folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        try:
            mode = folder.lstat()
        except FileNotFoundError:
            continue
        if (not stat.S_ISDIR(mode.st_mode) or not hasattr(os, "getuid")
                or mode.st_uid != os.getuid() or mode.st_mode & 0o077):
            raise PyramidError("Probe receipts need a private owner-only directory")
    return folders[-1] / (slot + ".json")


def _read(root, slot, *, archive=False):
    path = _store(root, slot, archive=archive)
    try:
        mode = path.lstat()
    except FileNotFoundError:
        return None
    if (not stat.S_ISREG(mode.st_mode) or mode.st_nlink != 1 or mode.st_uid != os.getuid()
            or mode.st_mode & 0o077 or mode.st_size > (MAX_ARCHIVE if archive else MAX_OUTPUT * 4)):
        raise PyramidError("Unsafe or oversized probe receipt")
    return json.loads(path.read_bytes())


def _publish(root, slot, record, *, archive=False):
    path = _store(root, slot, create=True, archive=archive)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        pending = Path(stream.name)
        try:
            data = json.dumps(record, ensure_ascii=False, sort_keys=True).encode()
            if len(data) > (MAX_ARCHIVE if archive else MAX_OUTPUT * 4):
                raise PyramidError("Probe receipt is too large")
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
            if archive:
                # A completed proof ID never changes, including on a repeated execution.
                os.link(pending, path)
            else:
                os.replace(pending, path)
        finally:
            pending.unlink(missing_ok=True)


def contributors(plan, *roots, include_reuse=False):
    """Collect the primary implementations that a claim or aggregate depends on."""
    nodes = node_map(plan)
    pending, seen = set(roots), set()
    while pending:
        nid = pending.pop()
        seen.add(nid)
        deps = {e["to"] for e in edges_from(plan, nid, AUDIT_BLOCKING | {"validated-by"})}
        deps.update(e["from"] for e in edges_to(plan, nid, {"contributes-to"}))
        if include_reuse:
            # Reviewers must also be independent of intermediate consumers.
            # Their reviews do not change the original producer's execution ID.
            deps.update(reused_producers(nodes[nid]))
        pending.update(key for key in deps - seen if nodes[key]["selection"] == "primary")
    return sorted(key for key in seen if nodes[key]["kind"] in EXECUTABLE_KINDS)


def _generation(state):
    return [state.get("created_at"), state.get("lifecycle", {}).get("restored_from"), state.get("selection_generation")]


def _identity(root, generation):
    meta = root / ".pyramid"
    if meta.is_symlink():
        raise PyramidError("Require canonical project metadata for probes")
    location = meta.stat()
    return digest([str(root), location.st_dev, location.st_ino, *generation])


def _request(root, plan, state, nid, subject, spec, fingerprint):
    contents = _snapshot(root, spec)
    identity = _identity(root, _generation(state))
    frontier = implementation_frontier(project_paths(root))
    workers = contributors(plan, nid)
    implementation = (frontier.get(nid) if workers == [nid] else
                      {"contributors": {key: frontier.get(key) for key in workers}})
    key = {"project": identity, "plan": plan["plan_id"], "node": nid, **subject}
    request = {
        **key, "implementation": implementation, "binding_sha256": digest(fingerprint),
        "adapter": spec["adapter"], "targets": spec["targets"],
        "inputs": {name: _sha(data) for name, data in contents.items()},
        "protected": spec["protected"], "python": sys.version,
        "executable_sha256": _sha(Path(sys.executable).read_bytes()),
        "runner_sha256": _sha(WORKER.read_bytes()), "options": list(OPTIONS),
        "cwd": "disposable-input-copy", "timeout_seconds": TIMEOUT,
    }
    return digest(key), request, contents


def _execute(request, contents):
    """Run the runtime's collector only after preview approval. No shell."""
    worker = WORKER.read_bytes()
    if _sha(worker) != request["runner_sha256"]:
        raise PyramidError("Collector changed after approval")
    with tempfile.TemporaryDirectory(prefix="pyramid-probe-") as directory:
        folder = Path(directory).resolve()
        for name, data in contents.items():
            path = folder / name
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("xb") as f:
                f.write(data)
        with tempfile.TemporaryFile() as output:
            try:
                proc = subprocess.run(
                    [sys.executable, *OPTIONS, "-c", worker.decode("utf-8"), *request["targets"]],
                    cwd=folder, env={"HOME": str(folder), "TMPDIR": str(folder), "PATH": os.defpath},
                    stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.DEVNULL, timeout=TIMEOUT)
            except (OSError, subprocess.TimeoutExpired):
                return {"exit_code": None, "raw": None}
            output.seek(0)
            raw = output.read(MAX_OUTPUT + 1)
        changed = False
        for name, data in contents.items():
            path = folder / name
            if path.resolve() != path or not path.is_file() or path.stat().st_size != len(data):
                changed = True
                break
            with path.open("rb") as stream:
                if stream.read(len(data) + 1) != data:
                    changed = True
                    break
        return {"exit_code": proc.returncode, "raw": None if changed or len(raw) > MAX_OUTPUT
                else raw.decode("utf-8", errors="replace")}


def _status(status, reason, proof_id=None):
    return {"status": status, "reason": reason, "proof_id": proof_id}


def _judge(request, receipt):
    """Reparse all exact target results. Never accept worker-supplied counts."""
    if receipt is None:
        return _status("proof_gap", "Collect execution evidence")
    if not isinstance(receipt, dict) or receipt.get("request_sha256") != digest(request):
        return _status("proof_gap", "Stale execution. Review the current inputs and collect again.")
    proof_id = receipt.get("proof_id")
    result = receipt.get("execution")
    if not result:
        return _status("interrupted", "Execution pending or interrupted")
    if (set(receipt) != {"request_sha256", "attempt", "execution", "proof_id"}
            or not isinstance(receipt["attempt"], str) or not re.fullmatch("[a-f0-9]{32}", receipt["attempt"])
            or not isinstance(result, dict) or set(result) != {"raw", "exit_code"} or not isinstance(proof_id, str)
            or proof_id != "PROBE-" + digest({k: v for k, v in receipt.items() if k != "proof_id"})):
        return _status("proof_gap", "Invalid execution receipt")
    try:
        parsed = json.loads(result["raw"])
        rows = parsed["observations"]
        ran = parsed["ran"]
        if (not isinstance(rows, list) or type(ran) is not int or type(result["exit_code"]) is not int
                or any(not isinstance(row, list) or len(row) != 2 or not all(isinstance(k, str) for k in row)
                       for row in rows)):
            raise ValueError
    except (TypeError, ValueError, KeyError, RecursionError):
        return _status("interrupted", "Execution returned no complete report", proof_id)
    for case, status in rows:
        if case in request["targets"] and status == "failed":
            return _status("implementation_defect", f"A required assertion failed in {case}", proof_id)
    if any(status == "wrong_module" or case.startswith("unittest.loader._FailedTest.") for case, status in rows):
        return _status("proof_gap", "A declared target was not loaded from its pinned module", proof_id)
    if any(status == "literal_only" for case, status in rows):
        return _status("proof_gap", "A target is empty or checks only literals", proof_id)
    if any(status == "error" for case, status in rows):
        return _status("interrupted", "A test or fixture raised an error", proof_id)
    if (result["exit_code"] != 0 or ran != len(request["targets"])
            or rows != [[target, "passed"] for target in request["targets"]]):
        return _status("proof_gap", "Require every declared target exactly once without skips", proof_id)
    return _status("passed", "All declared targets passed", proof_id)


def execution_summary(root, plan, state, spec, proof_id):
    """Record only host-derived data. Raw reports remain in private receipt storage."""
    from pyramid_verification import VerificationError
    try:
        owner = spec["owner"].split("/")[0]
        slot, request, _ = _request(root, plan, state, owner, *_contract_args(spec))
        receipt = _read(root, slot)
        status = _judge(request, receipt)
        if status["status"] != "passed" or status["proof_id"] != proof_id:
            raise VerificationError("proof_gap: execution changed since endorsement")
        execution = receipt["execution"]
        return {"criteria": spec["criteria"], "adapter": request["adapter"], "targets": request["targets"],
                "request_sha256": receipt["request_sha256"], "raw_output_sha256": _sha(execution["raw"].encode()),
                "exit_code": execution["exit_code"],
                "parsed_counts": {"passed": len(request["targets"]), "failed": 0, "skipped": 0}}
    except VerificationError:
        raise
    except (PyramidError, OSError, RuntimeError, ValueError) as exc:
        raise VerificationError("proof_gap: cannot recheck this execution") from exc


def _rule_args(record, fingerprint):
    return {"rule": record["id"]}, record.get("probe"), [record["revision"], fingerprint]


def _contract_args(contract):
    return {"requirement": contract["owner"].split("/")[1]}, contract["probe"], contract["contract_sha256"]


def _lookup(project, plan, state, nid, args):
    root = Path(project).resolve()
    try:
        slot, request, _ = _request(root, plan, state, nid, *args)
        return _judge(request, _read(root, slot))
    except (PyramidError, OSError, RuntimeError, ValueError, RecursionError) as exc:
        return _status("proof_gap", str(exc) if isinstance(exc, PyramidError) else "Probe data unavailable")


def rule_evidence(project, plan, state, record, node_id, fingerprint):
    return _lookup(project, plan, state, node_id, _rule_args(record, fingerprint))


def evidence(project, plan, state, nid):
    return {spec["requirement"]: _lookup(project, plan, state, spec["owner"].split("/")[0], _contract_args(spec))
            for spec in contracts(plan, nid) if "probe" in spec}


def _prepare(root, nid, requirement, rule):
    _, plan, state = load_project(root, recover=False)
    require_active(state, "run an execution probe")
    if nid not in state["nodes"] or bool(requirement) == bool(rule):
        raise PyramidError("Select a node and exactly one requirement or rule")
    if rule:
        try:
            from pyramid_rule_scope import probe_binding
        except ImportError as exc:
            raise PyramidError("Rule probes require a runtime with project rule scope support") from exc
        args = _rule_args(*probe_binding(root, plan, state, nid, rule))
    else:
        spec = next((s for s in contracts(plan, nid) if s["requirement"] == requirement and "probe" in s), None)
        if not spec:
            raise PyramidError("No approved probe is declared on this requirement")
        args = _contract_args(spec)
        nid = spec["owner"].split("/")[0]
    slot, request, contents = _request(root, plan, state, nid, *args)
    binding = (dict(revision=args[2][0], fingerprint=args[2][1]) if rule
               else dict(contract_sha256=args[2]))
    return slot, request, contents, state["context_id"], binding, _generation(state)


def collect(project, node_id, *, requirement=None, rule=None, approve=None):
    """A later approved attempt supersedes all earlier outcomes, including on interruption."""
    root = Path(project).expanduser().resolve()
    try:
        if not (root / ".pyramid/plan.json").is_file():
            raise PyramidError("No current plan to probe")
        with history_read(root) if approve is None else project_lock(project_paths(root)):
            slot, request, contents, context, binding, generation = _prepare(root, node_id, requirement, rule)
            old = _read(root, slot)
            approval = digest([request, context, old])
            data = {"schema": "pyramid-probe-v1", "request": request, "approval_sha256": approval}
            if approve is None:
                return {**data, "status": "preview", "current": _judge(request, old)}
            if approval != approve:
                raise PyramidError("Stale or mismatched execution approval. Preview again.")
            pending = {"request_sha256": digest(request), "attempt": secrets.token_hex(16)}
            _publish(root, slot, pending)
        execution = _execute(request, contents)
        with project_lock(project_paths(root)):
            if _prepare(root, node_id, requirement, rule)[1] != request or _read(root, slot) != pending:
                raise PyramidError("Probe inputs, authorization or current attempt changed during execution")
            receipt = {**pending, "execution": execution}
            receipt["proof_id"] = "PROBE-" + digest(receipt)
            # Keep the exact request with its original binding before the current
            # slot can be accepted. Neither lookup nor audit reads this archive.
            archive = dict(schema="pyramid-probe-archive-v1", generation=generation,
                           binding=binding, request=request, receipt=receipt)
            _publish(root, receipt["proof_id"], archive, archive=True)
            _publish(root, slot, receipt)
            return {**data, "status": "collected", "current": _judge(request, receipt),
                    "exit_code": execution["exit_code"]}
    except (ValueError, OSError, RuntimeError, RecursionError) as exc:
        if isinstance(exc, PyramidError):
            raise
        raise PyramidError(f"Execution evidence unavailable ({type(exc).__name__}). Check the inputs and private store.") from exc


def historical(project, node, rule, requirement, proof_id):
    """Check one private execution in its original checkout without renewing it."""
    error = "No verified historical probe for this project, owner, target and proof ID"
    if not re.fullmatch("PROBE-[a-f0-9]{64}", proof_id) or bool(rule) == bool(requirement):
        raise PyramidError(error)
    root = Path(project).expanduser().resolve()
    try:
        with history_read(root):
            load_project(root, recover=False)
            record = _read(root, proof_id, archive=True)
            if not isinstance(record, dict) or record.get("schema") != "pyramid-probe-archive-v1":
                raise PyramidError(error)
            request, binding, receipt = record["request"], record["binding"], record["receipt"]
            generation = record["generation"]
            if (not isinstance(generation, list) or len(generation) != 3
                    or any(v is not None and not isinstance(v, str) for v in generation)
                    or set(binding) != ({"revision", "fingerprint"} if rule else {"contract_sha256"})):
                raise PyramidError(error)
            fingerprint = [binding["revision"], binding["fingerprint"]] if rule else binding["contract_sha256"]
            if (request["node"] != node or request.get("rule") != rule or request.get("requirement") != requirement
                    or request["project"] != _identity(root, generation)
                    or request["binding_sha256"] != digest(fingerprint)):
                raise PyramidError(error)
            outcome = _judge(request, receipt)
            if outcome["proof_id"] != proof_id:
                raise PyramidError(error)
            return dict(schema="pyramid-probe-history-v1", historical=outcome, request=request,
                        binding=binding, exit_code=receipt["execution"]["exit_code"])
    except (OSError, KeyError, TypeError, AttributeError, ValueError, RecursionError) as exc:
        raise PyramidError(error) from exc


def add_commands(sub):
    from pyramid_cli_options import add_json, add_project
    parser = sub.add_parser("probe", help="Review a configured unittest run or execute the exact approved preview")
    add_project(parser)
    parser.add_argument("--node", required=True)
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("--rule")
    target.add_argument("--requirement")
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--approve", metavar="SHA256", help="Approve this exact preview for local execution")
    action.add_argument("--proof-id", help="Inspect one historical execution at its original owner and target")
    add_json(parser)


def run(args):
    if getattr(args, "proof_id", None) is not None:
        return historical(args.project, args.node, args.rule, args.requirement, args.proof_id), 0
    data = collect(args.project, args.node, requirement=args.requirement, rule=args.rule, approve=args.approve)
    return data, int(args.approve is not None and data["current"]["status"] != "passed")
