"""Dispatch one Check candidate per current, audit-ready implementation."""
import os
import tempfile
from contextlib import contextmanager
from pathlib import Path

from pyramid_check_holds import (WAITING, Attempt, CheckStopped, UnpublishedCheck, audit_binding, audited_version,
                                 authorize, beside, locate, older_stops)
from pyramid_errors import PyramidError
from pyramid_files import load_json, project_lock, project_paths
from pyramid_interruptions import diagnose
from pyramid_model_hosts import run_worker
from pyramid_model_receipts import equal_runs, verified_run
from pyramid_stage_context import DEFAULT_CONTEXT_BYTES, PacketTooLarge
from pyramid_stage_dispatch import active_binding, dispatch_stage, publish_output
from pyramid_state import canonical_sha256, require_active
from pyramid_storage import implementation_frontier, load_assurance_bundle, load_project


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


def direct_check(paths, operation, nid, budget, binding, memory, instructions, output, *, worker,
                 retry_denied=None, approval_reference=None, **kwargs):
    """Run an explicit audit. Scans find its candidate until the coordinator submits it."""
    with check_claim(paths, binding["plan_id"], nid) as claimed:
        if not claimed:
            raise PyramidError("A Check is already running for this task")
        with project_lock(paths):
            check = locate(paths, binding)
            stop = check.stop()
            approval = authorize(stop, retry_denied, approval_reference, resume=WAITING)
        result = send_check(paths, check, stop, approval, budget, memory, instructions, check.candidate, worker=worker,
                            **kwargs)
    try:
        publish_output(output, load_json(check.candidate))
    except (PyramidError, OSError) as exc:
        raise PyramidError(f"Check completed. Its candidate is saved as {check.candidate}. "
                           f"Cannot write --output: {exc}") from exc
    return {**result, "output": str(output)}


def requested_context(paths, binding, memory):
    """What the next request for this Check would add to its packet. Reads only."""
    with project_lock(paths):
        check = locate(paths, binding, older=older_stops(paths))
        return check.requested_context(check.stop(), memory)


def pending_nodes(plan, state, nid):
    return [node["id"] for node in plan["nodes"]
            if (nid is None or node["id"] == nid) and node["selection"] == "primary"
            and state["nodes"][node["id"]]["execution"] == "implemented"
            and state["nodes"][node["id"]]["verification"] == "pending"]


def send_check(paths, check, stop, approval, budget, memory, instructions, output, *, worker, scan=False, **kwargs):
    """The only route to a Check worker. Return its result beside any remaining stop.

    A scan that was overtaken by another change returns nothing.
    """
    binding = check.binding
    # Replace a stale candidate only after the replacement has a verified receipt.
    with tempfile.TemporaryDirectory(dir=output.parent) as temporary:
        candidate = Path(temporary) / "candidate.json"
        attempt = Attempt(paths, check, stop, approval, memory, budget)
        with attempt as gate:
            result = dispatch_stage(paths, "audit", binding["node"], budget, binding, memory, instructions, candidate,
                                    worker=gate(worker), retry_approval=approval, audited=check.version,
                                    recovery=check.requested_context(stop, memory), **kwargs)
            published = publish_check(paths, check, candidate, output, scan)
    return {**result, **attempt.remaining()} if published else None


def publish_check(paths, check, candidate, output, scan):
    """Keep the pending marker until the verified candidate has been published."""
    binding = check.binding
    try:
        with project_lock(paths):
            if scan:
                _, plan, state = load_project(paths["root"])
                if (plan["plan_id"] != binding["plan_id"]
                        or state.get("selection_generation") != binding.get("selection_generation")
                        or not pending_nodes(plan, state, binding["node"])
                        or check.own != audited_version(plan, state, implementation_frontier(paths), binding["node"])):
                    return False
            os.replace(candidate, output)
            return True
    except (PyramidError, OSError) as exc:
        raise UnpublishedCheck(f"Check ran but its candidate could not be saved: {exc}") from exc


def saved_check(paths, plan, binding, output):
    """A saved candidate with the receipt of the current binding, whatever version it concerns."""
    if not output.exists():
        return None
    node = next(node for node in plan["nodes"] if node["id"] == binding["node"])
    try:
        return {"status": "ready", "output": str(output),
                **verified_run(paths, plan, "audit", load_json(output), node, binding["guard"])}
    except PyramidError:
        return None


def ready_check(paths, plan, check, *names):
    """The first of these candidates that concerns the current version, and the file for a new one.

    A result of another version keeps its file.
    """
    for name in names:
        output = check.candidate.with_name(name)
        saved = saved_check(paths, plan, check.binding, output)
        if not saved or check.answered_by(saved["model_run"]):
            return saved, output
    return None, output


def current_packet(project, run, binding, memory, budget):
    """An automatic candidate is reused only for the packet that would be sent now."""
    recovery = run.get("context_recovery")
    try:
        if recovery and recovery["base_context_sha256"] == canonical_sha256(memory):
            _, memory = active_binding(project, "audit", binding["node"], budget, recovery=recovery["request"])
    except PacketTooLarge:
        raise  # The packet is known, but this budget does not hold it. Another request would only show that again.
    except (PyramidError, KeyError, TypeError, AttributeError):
        return False  # The receipt is damaged, so nobody can tell which packet it answered.
    return run.get("stage_context_sha256") == canonical_sha256(memory)


def run_check(paths, plan_id, policy_hash, nid, budget, *, targeted=False, generation=None,
              retry_denied=None, approval_reference=None):
    with check_claim(paths, plan_id, nid) as claimed:
        if not claimed:
            return {"status": "running"}
        with project_lock(paths):
            _, plan, state = load_project(paths["root"])
            if (plan["plan_id"] != plan_id or canonical_sha256(plan.get("model_policy")) != policy_hash
                    or state.get("selection_generation") != generation or not pending_nodes(plan, state, nid)):
                return {"status": "superseded"}
            _, baseline, assurance = load_assurance_bundle(paths, plan)
            frontier = implementation_frontier(paths)
            check = locate(paths, audit_binding(plan, state, nid, baseline, assurance, frontier), plan=plan,
                           state=state, frontier=frontier)
            stop = check.stop()

            def waiting(blockers):
                """Whatever else a Check waits for, its report names the saved stop and the files to inspect."""
                return {"status": "waiting", **(stop.report if stop else {}),
                        "blockers": [*blockers, *(stop.notes if stop else ())]}

            # A completed candidate needs no other request, even if a later one stopped.
            ready, _ = ready_check(paths, plan, check, check.candidate.name)
            if ready and not retry_denied:
                return {**ready, **beside(stop)}
            # A diagnosed obligation needs an explicit, evidence-bearing Check
            # request. A later sibling pass supplies no resolution by itself.
            last = state["nodes"][nid].get("last_audit") or {}
            pending = [c["id"] for c in last.get("checks", []) if c.get("failure_class")
                       and c["failure_class"] != "implementation_defect" and c.get("result") == "failed"]
            if pending:
                return waiting(f"Submit an explicit audit with fresh evidence for {cid}" for cid in pending)
            try:
                binding, memory = active_binding(paths["root"], "audit", nid, budget)
                if memory["audit_blockers"]:
                    return waiting(memory["audit_blockers"])
                # 5.3 looks for a result under the name of its packet. Another version can have an equal packet.
                ready, automatic = ready_check(paths, plan, check, *(
                    canonical_sha256(parts) + ".json" for parts in ([binding, memory], [binding, memory, check.own])))
                for run in equal_runs(paths, ready["model_run"]) if ready and not retry_denied else ():
                    if check.answered_by(run) and current_packet(paths["root"], run, binding, memory, budget):
                        return {**ready, "model_run": run, **beside(stop)}
            except (PyramidError, OSError) as exc:
                raise CheckStopped(str(exc), stop) if stop else exc
            # Unrelated work never resumes a stopped Check. Naming the task may follow up a review timeout.
            resume = {"approval-timeout"} if targeted else ()
            approval = authorize(stop, retry_denied, approval_reference, resume=resume)
            output = check.candidate if approval else automatic
        instruction = (Path(__file__).resolve().parent.parent / "references" / "automatic-check.md").read_text(
            encoding="utf-8")
        try:
            result = send_check(paths, check, stop, approval, budget, memory, instruction, output,
                                worker=run_worker, scan=True)
        except (PyramidError, OSError) as exc:
            return interrupted(exc)
        if not result:
            return {"status": "superseded"}
        return {"status": "ready", "output": str(output),
                **{key: result[key] for key in ("model_run", "reason", "interruption", "hold_sha256") if key in result}}


def interrupted(exc):
    """Report the saved stop when there is one. Otherwise describe the error itself."""
    stopped = isinstance(exc, CheckStopped)
    record = (stopped and exc.interruption) or diagnose(str(exc))
    if stopped or record["category"] in WAITING:
        return {"status": "waiting", "blockers": [str(exc)], "interruption": record,
                **({"hold_sha256": exc.hold_sha256} if stopped and exc.hold_sha256 else {})}
    return {"status": "retryable", "reason": str(exc), "interruption": record}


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
