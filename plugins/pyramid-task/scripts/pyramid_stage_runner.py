"""Dispatch one Check candidate per current, audit-ready implementation."""
import os
import tempfile
from contextlib import contextmanager
from pathlib import Path

from pyramid_errors import PyramidError
from pyramid_files import load_json, project_lock, project_paths
from pyramid_model_hosts import run_worker
from pyramid_model_receipts import verified_run
from pyramid_stage_context import DEFAULT_CONTEXT_BYTES
from pyramid_stage_dispatch import active_binding, dispatch_stage
from pyramid_state import canonical_sha256, require_active
from pyramid_storage import load_project


@contextmanager
def check_claim(path):
    """A process exit releases this claim, including after an interrupted host call."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as handle:
        try:
            if os.name == "nt":
                import msvcrt
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except (BlockingIOError, PermissionError):
            yield False
            return
        yield True


def pending_nodes(plan, state, nid):
    return [node["id"] for node in plan["nodes"]
            if (nid is None or node["id"] == nid) and node["selection"] == "primary"
            and state["nodes"][node["id"]]["execution"] == "implemented"
            and state["nodes"][node["id"]]["verification"] == "pending"]


def run_check(paths, plan_id, policy_hash, nid, budget):
    folder = paths["meta"] / "model-runs" / "checks"
    claim_key = canonical_sha256([plan_id, policy_hash, nid])
    with check_claim(folder / (claim_key + ".lock")) as claimed:
        if not claimed:
            return {"status": "running"}
        with project_lock(paths):
            _, plan, state = load_project(paths["root"])
            if (plan["plan_id"] != plan_id or canonical_sha256(plan.get("model_policy")) != policy_hash
                    or not pending_nodes(plan, state, nid)):
                return {"status": "superseded"}
            # A diagnosed obligation needs an explicit, evidence-bearing Check
            # request. A later sibling pass supplies no resolution by itself.
            last = state["nodes"][nid].get("last_audit") or {}
            pending = [c["id"] for c in last.get("checks", []) if c.get("failure_class")
                       and c["failure_class"] != "implementation_defect" and c.get("result") == "failed"]
            if pending:
                return {"status": "waiting", "blockers": [
                    f"Submit an explicit audit with fresh evidence for {cid}" for cid in pending]}
            binding, memory = active_binding(paths["root"], "audit", nid, budget)
            if memory["audit_blockers"]:
                return {"status": "waiting", "blockers": memory["audit_blockers"]}
            key = canonical_sha256([binding, memory])
            output = folder / (key + ".json")
            if output.exists():
                node = next(node for node in plan["nodes"] if node["id"] == nid)
                try:
                    receipt = verified_run(paths, plan, "audit", load_json(output), node, binding["guard"])
                except PyramidError:
                    receipt = None
                if receipt:
                    run = receipt["model_run"]
                    delivered = memory
                    recovery = run.get("context_recovery")
                    if recovery and recovery["base_context_sha256"] == canonical_sha256(memory):
                        _, delivered = active_binding(paths["root"], "audit", nid, budget, recovery=recovery["request"])
                    if run.get("stage_context_sha256") == canonical_sha256(delivered):
                        return {"status": "ready", "output": str(output), **receipt}
        instruction = (Path(__file__).resolve().parent.parent / "references" / "automatic-check.md").read_text(
            encoding="utf-8")
        # Replace a stale candidate only after the replacement has a verified receipt.
        with tempfile.TemporaryDirectory(dir=folder) as temporary:
            candidate = Path(temporary) / "candidate.json"
            result = dispatch_stage(paths, "audit", nid, budget, binding, memory, instruction, candidate, worker=run_worker)
            os.replace(candidate, output)
        return {"status": "ready", "output": str(output), "model_run": result["model_run"]}


def pending_checks(project, nid=None, budget=DEFAULT_CONTEXT_BYTES, *, host=None, expected_policy=None):
    paths = project_paths(project)
    with project_lock(paths):
        _, plan, state = load_project(project)
        require_active(state, "dispatch pending checks")
        policy = plan.get("model_policy")
        if policy is None or (host and policy["host"] != host):
            raise PyramidError("This intent has no matching host model selection")
        policy_hash = canonical_sha256(policy)
        if expected_policy and expected_policy != (plan["plan_id"], policy_hash):
            return []
        if nid and nid not in state["nodes"]:
            raise PyramidError(f"Unknown node: {nid}")
        targets = pending_nodes(plan, state, nid)
    checks = []
    for target in targets:
        try:
            result = run_check(paths, plan["plan_id"], policy_hash, target, budget)
        except (PyramidError, OSError) as exc:
            result = {"status": "retryable", "reason": str(exc)}
        checks.append({"node": target, **result})
    return checks


def checks_after_commit(project, event, nid=None, budget=DEFAULT_CONTEXT_BYTES):
    """Never misreport a committed lifecycle transition as a failed update."""
    binding = event["payload"]["model_run"]["binding"]
    try:
        return pending_checks(project, nid, budget, expected_policy=(binding["plan_id"], binding["policy_sha256"]))
    except (PyramidError, OSError) as exc:
        return [{"node": nid, "status": "retryable", "reason": str(exc)}]
