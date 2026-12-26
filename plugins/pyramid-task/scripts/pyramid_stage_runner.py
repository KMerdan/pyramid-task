"""Dispatch one Check candidate per current, audit-ready implementation."""
import os
import tempfile
from contextlib import contextmanager
from pathlib import Path

from pyramid_check_holds import (WAITING, UnconfirmedCheck, audit_attempt, authorize_retry,
                                 current_holds, describe_holds)
from pyramid_errors import PyramidError
from pyramid_files import load_json, project_lock, project_paths
from pyramid_interruptions import ACTIONS, diagnose, interruption
from pyramid_model_hosts import run_worker
from pyramid_model_receipts import verified_run
from pyramid_stage_context import DEFAULT_CONTEXT_BYTES
from pyramid_stage_dispatch import active_binding, dispatch_stage
from pyramid_state import canonical_sha256, require_active
from pyramid_storage import load_project


@contextmanager
def check_claim(paths, plan_id, nid):
    """A process exit releases this claim, including after an interrupted host call."""
    path = paths["meta"] / "model-runs" / "checks" / (canonical_sha256([plan_id, nid]) + ".lock")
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


def direct_check(paths, operation, nid, budget, binding, memory, instructions, output, *,
                 retry_denied=None, approval_reference=None, **kwargs):
    """Serialize explicit audits with scans, including the publication of a late refusal."""
    with check_claim(paths, binding["plan_id"], nid) as claimed:
        if not claimed:
            raise PyramidError("A Check is already running for this task")
        with project_lock(paths):
            hold, holds = current_holds(paths, binding)
            info = describe_holds(binding, holds)
            approval = None
            if retry_denied is not None or approval_reference is not None:
                approval = authorize_retry(info, retry_denied, approval_reference)
            elif set(info["categories"]) & {"denied", "unconfirmed"}:
                raise PyramidError("Check denied or unconfirmed. Review before authorizing a retry. "
                                   f"hold_sha256={info['hold_sha256']}")
        with audit_attempt(paths, hold, binding, memory, budget, retry=bool(approval),
                           clear=holds if approval else ()):
            return dispatch_stage(paths, operation, nid, budget, binding, memory, instructions, output,
                                  retry_approval=approval, **kwargs)


def pending_nodes(plan, state, nid):
    return [node["id"] for node in plan["nodes"]
            if (nid is None or node["id"] == nid) and node["selection"] == "primary"
            and state["nodes"][node["id"]]["execution"] == "implemented"
            and state["nodes"][node["id"]]["verification"] == "pending"]


def publish_check(paths, binding, candidate, output):
    """Keep the pending marker until the verified candidate has been published."""
    try:
        with project_lock(paths):
            _, plan, state = load_project(paths["root"])
            if (plan["plan_id"] != binding["plan_id"]
                    or state.get("selection_generation") != binding.get("selection_generation")
                    or not pending_nodes(plan, state, binding["node"])):
                return False
            os.replace(candidate, output)
            return True
    except (PyramidError, OSError) as exc:
        raise UnconfirmedCheck(f"Check ran but its candidate could not be saved: {exc}") from exc


def run_check(paths, plan_id, policy_hash, nid, budget, *, targeted=False, generation=None,
              retry_denied=None, approval_reference=None):
    folder = paths["meta"] / "model-runs" / "checks"
    with check_claim(paths, plan_id, nid) as claimed:
        if not claimed:
            return {"status": "running"}
        with project_lock(paths):
            _, plan, state = load_project(paths["root"])
            if (plan["plan_id"] != plan_id or canonical_sha256(plan.get("model_policy")) != policy_hash
                    or state.get("selection_generation") != generation or not pending_nodes(plan, state, nid)):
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
            hold, holds = current_holds(paths, binding)
            approval = None
            if retry_denied and not holds:
                raise PyramidError("No matching denied Check to retry")
            if holds:
                try:
                    info = describe_holds(binding, holds)
                except PyramidError as exc:
                    return {"status": "waiting", "blockers": [str(exc)]}
                categories = set(info["categories"])
                if retry_denied:
                    if not targeted:
                        raise PyramidError("Retry requires one explicit target")
                    approval = authorize_retry(info, retry_denied, approval_reference)
                elif not targeted or categories != {"approval-timeout"}:
                    return {"status": "waiting", "blockers": [ACTIONS[c] for c in sorted(categories)],
                            "interruption": next(iter(holds.values())), "hold_sha256": info["hold_sha256"]}
            key = canonical_sha256([binding, memory])
            output = folder / (key + ".json")
            if not holds and output.exists():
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
            try:
                with audit_attempt(paths, hold, binding, memory, budget, retry=bool(approval), clear=holds):
                    result = dispatch_stage(paths, "audit", nid, budget, binding, memory, instruction, candidate,
                                            worker=run_worker, retry_approval=approval)
                    if not publish_check(paths, binding, candidate, output):
                        return {"status": "superseded"}
            except (PyramidError, OSError) as exc:
                return interrupted(exc)
        return {"status": "ready", "output": str(output), "model_run": result["model_run"]}


def interrupted(exc):
    diagnostic = interruption("unconfirmed") if isinstance(exc, UnconfirmedCheck) else diagnose(str(exc))
    if diagnostic["category"] in WAITING:
        return {"status": "waiting", "blockers": [str(exc)], "interruption": diagnostic}
    return {"status": "retryable", "reason": str(exc), "interruption": diagnostic}


def pending_checks(project, nid=None, budget=DEFAULT_CONTEXT_BYTES, *, host=None, expected_policy=None,
                   retry_denied=None, approval_reference=None):
    if retry_denied is not None or approval_reference is not None:
        if not (nid and retry_denied and approval_reference and approval_reference.strip() and not expected_policy):
            raise PyramidError("Provide --node, --retry-denied and --approval-reference for one approved retry")
    paths = project_paths(project)
    with project_lock(paths):
        _, plan, state = load_project(project)
        require_active(state, "dispatch pending checks")
        policy = plan.get("model_policy")
        if policy is None or (host and policy["host"] != host):
            raise PyramidError("This intent has no matching host model selection")
        policy_hash = canonical_sha256(policy)
        generation = state.get("selection_generation")
        if expected_policy and expected_policy != (plan["plan_id"], policy_hash, generation):
            return []
        if nid and nid not in state["nodes"]:
            raise PyramidError(f"Unknown node: {nid}")
        targets = pending_nodes(plan, state, nid)
    checks = []
    for target in targets:
        try:
            result = run_check(paths, plan["plan_id"], policy_hash, target, budget,
                               targeted=expected_policy is None and nid is not None, generation=generation,
                               retry_denied=retry_denied, approval_reference=approval_reference)
        except (PyramidError, OSError) as exc:
            if retry_denied:
                raise
            result = interrupted(exc)
        checks.append({"node": target, **result})
    return checks


def checks_after_commit(project, event, nid=None, budget=DEFAULT_CONTEXT_BYTES):
    """Never misreport a committed lifecycle transition as a failed update."""
    binding = event["payload"]["model_run"]["binding"]
    try:
        expected = (binding["plan_id"], binding["policy_sha256"], binding.get("selection_generation"))
        return pending_checks(project, nid, budget, expected_policy=expected)
    except (PyramidError, OSError) as exc:
        return [{"node": nid, **interrupted(exc)}]
