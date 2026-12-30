"""Dispatch one Check candidate per current, audit-ready implementation."""
import os
import tempfile
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path

from pyramid_audit_rules import refusal
from pyramid_check_holds import (WAITING, Attempt, CheckStopped, UnpublishedCheck, audit_binding, authorize, beside,
                                 locate, older_stops)
from pyramid_errors import PyramidError, described
from pyramid_files import load_json, project_lock, project_paths
from pyramid_interruptions import diagnose
from pyramid_model_hosts import run_worker
from pyramid_model_receipts import keep_earlier, kept, load_receipt, receipt_path, verified_run
from pyramid_open_findings import beside_findings
from pyramid_stage_context import DEFAULT_CONTEXT_BYTES, PacketTooLarge
from pyramid_stage_dispatch import active_binding, dispatch_stage, publish_output, requested_packet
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


def add_refused(paths, nid, exc):
    """Preserve an interrupted Check's error and stop while disclosing any refused 5.3 results."""
    report = beside_findings(paths, {nid: {}})[nid]
    if "refused" in report:
        exc.refused = report["refused"]


@contextmanager
def report_refused_on_error(paths, nid):
    try:
        yield
    except PyramidError as exc:
        add_refused(paths, nid, exc)
        raise


def direct_check(paths, operation, nid, budget, binding, memory, instructions, output, *, worker,
                 retry_denied=None, approval_reference=None, **kwargs):
    """Run an explicit audit. Scans find its candidate until the coordinator submits it."""
    with report_refused_on_error(paths, nid), check_claim(paths, binding["plan_id"], nid) as claimed:
        if not claimed:
            raise PyramidError("A Check is already running for this task")
        with project_lock(paths):
            check = locate(paths, binding)
            stop = next_request(paths, check.stop(), binding, memory, budget)
            approval = authorize(stop, retry_denied, approval_reference, resume=WAITING)
        result = send_check(paths, check, stop, approval, budget, memory, instructions, check.candidate, worker=worker,
                            **kwargs)
    try:
        publish_output(output, load_json(check.candidate))
    except (PyramidError, OSError) as exc:
        raise PyramidError(f"Check completed. Its candidate is saved as {check.candidate}. "
                           f"Cannot write --output: {exc}") from exc
    return beside_findings(paths, {nid: {**result, "output": str(output)}})[nid]


def next_request(paths, stop, binding, memory, budget, asked=()):
    """The stop with a note about the record that the next request adds, unless the stop itself names that record.

    An approval is spent before anything is sent. So the budget must hold this packet before anybody decides on it.
    """
    if not stop:
        return None
    named = stop.record.get("context_recovery")
    try:
        _, added = requested_packet(paths["root"], binding, budget, memory, named, *asked)
    except PacketTooLarge as exc:
        raise CheckStopped(str(exc), stop) from exc
    if not added or added == named:
        return stop
    request = added["request"]
    part = " ".join(f"{kind} {request[kind]}" for kind in ("key", "index") if kind in request)
    return replace(stop, notes=(*stop.notes, f"The next request of a scan also contains the {part} of "
                                             f"{request['source']}, because a completed Check asked for it."))


def requested_context(paths, binding):
    """What a worker of this Check asked for before it stopped. Reads only."""
    with project_lock(paths):
        stop = locate(paths, binding, older=older_stops(paths)).stop()
        return stop and stop.record.get("context_recovery")


def pending_nodes(plan, state, nid):
    return [node["id"] for node in plan["nodes"]
            if (nid is None or node["id"] == nid) and node["selection"] == "primary"
            and state["nodes"][node["id"]]["execution"] == "implemented"
            and state["nodes"][node["id"]]["verification"] == "pending"]


def send_check(paths, check, stop, approval, budget, memory, instructions, output, *, worker, scan=False, asked=(),
               problems=(), **kwargs):
    """The only route to a Check worker. Return its result beside any remaining stop and other `problems`.

    A worker that `asked` for one more record already answered the same first packet, so only the packet with
    that record is sent. A scan that was overtaken by another change returns nothing.
    """
    binding = check.binding
    with project_lock(paths):
        keep_proven(paths, binding, output)
    # Replace a stale candidate only after the replacement has a verified receipt.
    with tempfile.TemporaryDirectory(dir=output.parent) as temporary:
        candidate = Path(temporary) / "candidate.json"
        attempt = Attempt(paths, check, stop, approval, memory, budget)
        with attempt as gate:
            result = dispatch_stage(paths, "audit", binding["node"], budget, binding, memory, instructions, candidate,
                                    worker=gate(worker), retry_approval=approval, audited=check.version,
                                    requests=(attempt.recovery, *asked), **kwargs)
            published = publish_check(paths, check, candidate, output, scan)
    return {**result, **attempt.remaining(*problems)} if published else None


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
                        or check.own != locate(paths, binding, plan=plan, state=state, older=()).own):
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


def keep_proven(paths, binding, output):
    """This Check replaces the file. A result that a receipt proves still counts, so save it beside the file."""
    try:
        load_receipt(paths, binding, canonical_sha256(load_json(output)))
    except (PyramidError, OSError):
        return
    keep_earlier(output)


def damaged_checks(paths, binding, *outputs):
    """What is wrong with the saved results. The next Check can replace these files, so its report tells it."""
    problems = []
    for path in (path for output in outputs for path in (output, *kept(output)) if path.exists()):
        try:
            digest = canonical_sha256(load_json(path))
            receipt = receipt_path(paths, binding, digest)
            for proof in (receipt, *kept(receipt)):
                load_receipt(paths, binding, digest, proof)
        except (PyramidError, OSError) as exc:
            problems.append(f"The saved result {path.name} is incomplete or damaged. {exc}.")
    return problems


def ready_checks(paths, plan, check, output):
    """The results of the current version saved in this file and beside it, once with each receipt."""
    for path in (output, *kept(output)):
        saved = saved_check(paths, plan, check.binding, path)
        for run in check.receipts(saved["model_run"]) if saved else ():
            yield {**saved, "model_run": run}


def automatic_checks(paths, plan, check, memory):
    """The file for an automatic result, and the results of the current version that got the same first packet.

    5.3 looks for a result under the name of that packet. A result of another version keeps the file.
    """
    for output in check.automatic_outputs(memory):
        results = [*ready_checks(paths, plan, check, output)]
        if results or not saved_check(paths, plan, check.binding, output):
            break
    return output, results


def refused_by_audit(paths, plan, state, nid, output, receipt):
    problem = refusal(paths, plan, state, nid, load_json(Path(output)), receipt=receipt)
    return problem and f"The saved result {output} would be refused: {problem}"


def audit_again(problems):
    """Another scan would get the same answer, so only an explicit audit with other evidence helps."""
    return [f"Submit an explicit audit. {problem}" for problem in problems]


def answered(project, results, binding, memory, budget):
    """The results whose Check got exactly what would be sent now, with the record that its worker asked for."""
    for result in results:
        run = result["model_run"]
        packet, _ = requested_packet(project, binding, budget, memory, run.get("context_recovery"))
        if run.get("stage_context_sha256") == canonical_sha256(packet):
            yield result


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
            current = audit_binding(plan, state, nid, baseline, assurance, frontier, project=paths["root"])
            check = locate(paths, current, plan=plan, state=state, frontier=frontier)
            stop = check.stop()

            refused = {}

            def waiting(blockers=()):
                """Whatever else a Check waits for, its report names the saved stop and the files to inspect."""
                return {"status": "waiting", **(stop.report if stop else {}),
                        "blockers": [*audit_again(refused.values()), *blockers, *(stop.notes if stop else ())]}

            def offered(results):
                """The first completed result that `audit` accepts. It needs no other request, even if a later one stopped."""
                for done in () if retry_denied else results:
                    digest = done["model_run"]["output_sha256"]
                    problem = refused.get(digest) or refused_by_audit(paths, plan, state, nid, done["output"], done["model_run"])
                    if not problem:
                        return {**done, **beside(stop)}
                    refused[digest] = problem
                return None

            ready = offered(ready_checks(paths, plan, check, check.candidate))
            if ready:
                return ready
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
                automatic, results = automatic_checks(paths, plan, check, memory)
                ready = offered(answered(paths["root"], results, binding, memory, budget))
                if ready or refused:
                    return ready or waiting()
                asked = [done["model_run"].get("context_recovery") for done in results]
                stop = next_request(paths, stop, binding, memory, budget, asked)
            except (PyramidError, OSError) as exc:
                raise CheckStopped(str(exc), stop) if stop else exc
            # Unrelated work never resumes a stopped Check. Naming the task may follow up a review timeout.
            resume = {"approval-timeout"} if targeted else ()
            approval = authorize(stop, retry_denied, approval_reference, resume=resume)
            output = check.candidate if approval else automatic
            problems = damaged_checks(paths, check.binding, check.candidate, automatic)
        instruction = (Path(__file__).resolve().parent.parent / "references" / "automatic-check.md").read_text(
            encoding="utf-8")
        try:
            result = send_check(paths, check, stop, approval, budget, memory, instruction, output, worker=run_worker,
                                scan=True, asked=asked, problems=problems)
        except (PyramidError, OSError) as exc:
            return interrupted(exc)
        if not result:
            return {"status": "superseded"}
        with project_lock(paths):
            problem = refused_by_audit(paths, plan, state, nid, output, result["model_run"])
        return {**({"status": "waiting", "blockers": audit_again([problem])} if problem else
                   {"status": "ready", "output": str(output), "model_run": result["model_run"]}),
                **{key: result[key] for key in ("reason", "interruption", "hold_sha256") if key in result}}


def interrupted(exc):
    """Report the saved stop when there is one. Otherwise describe the error itself."""
    stopped, message = isinstance(exc, CheckStopped), described(exc)
    record = (stopped and exc.interruption) or diagnose(message)
    if stopped or record["category"] in WAITING:
        return {"status": "waiting", "blockers": [message], "interruption": record,
                **({"hold_sha256": exc.hold_sha256} if stopped and exc.hold_sha256 else {})}
    return {"status": "retryable", "reason": message, "interruption": record}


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
    reports = {}
    for target in targets:
        try:
            reports[target] = run_check(paths, plan["plan_id"], policy_hash, target, budget,
                                        targeted=expected_policy is None and nid is not None, generation=generation,
                                        retry_denied=retry_denied, approval_reference=approval_reference)
        except Exception as exc:  # Whatever went wrong here concerns this node only.
            if retry_denied:
                raise
            reports[target] = interrupted(exc)
    return [{"node": target, **report} for target, report in beside_findings(paths, reports).items()]


def checks_after_commit(project, event, nid=None, budget=DEFAULT_CONTEXT_BYTES):
    """Never misreport a committed lifecycle transition as a failed update."""
    binding = event["payload"]["model_run"]["binding"]
    try:
        expected = (binding["plan_id"], binding["policy_sha256"], binding.get("selection_generation"))
        return pending_checks(project, nid, budget, expected_policy=expected)
    except Exception as exc:
        return [{"node": nid, **interrupted(exc)}]
