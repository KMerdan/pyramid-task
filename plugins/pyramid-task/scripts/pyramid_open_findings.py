"""List the worker findings that a model change retires, so the owner sees them before approving.

A finding is open until an accepted result contains it or its subject changes. Whatever
cannot be read gets an entry of its own and hides nothing else.
"""
import os
import re

from pyramid_audit_rules import refusal
from pyramid_check_holds import audit_binding, locate
from pyramid_check_legacy import Ledger
from pyramid_errors import PyramidError
from pyramid_files import listed, load_json
from pyramid_model_receipts import DIGEST, failed_checks, load_receipt
from pyramid_stage_context import visible_notes
from pyramid_state import canonical_sha256, context_identity, task_mutation_guard
from pyramid_storage import implementation_frontier, load_assurance_bundle

UNREADABLE = (PyramidError, OSError)
# A result file, or one that a later result of the same first packet replaced.
RESULT = re.compile(r"[a-f0-9]{64}(\.[a-f0-9]{16})?")


def open_findings(paths, plan, state):
    """Each finding with its node and operation. No node means the whole intent, or a file that names none."""
    _, baseline, assurance = load_assurance_bundle(paths, plan)
    receipts, damaged = saved_receipts(paths["meta"] / "model-runs")
    submitted = submitted_receipts(paths)
    found = [*worker_notes(paths, plan, state, baseline, assurance, receipts),
             *unsubmitted_checks(paths, plan, state, baseline, assurance, receipts, submitted)]
    # The ledger keeps what a submitted result said. Every other damaged receipt can hide a finding.
    reported = " ".join(entry.get("unreadable", "") for entry in found)
    found += ({"node": None, "unreadable": problem} for name, problem in damaged.items()
              if name not in submitted and name not in reported)
    return sorted(found, key=lambda entry: [entry.get(key) or "" for key in ("node", "operation", "output_sha256")]
                  + [entry.get("refused", {}).get("output_sha256", ""), entry.get("unreadable", "")])


def saved_records(folder, names=DIGEST):
    """The records of a folder and the problems with those that cannot be read, by name."""
    records, damaged = {}, {}
    for path in listed(folder, ".json"):
        if names.fullmatch(path.stem):
            try:
                records[path.stem] = load_json(path)
            except UNREADABLE as exc:
                damaged[path.stem] = str(exc)
    return records, damaged


def receipt_name(record):
    return canonical_sha256([record.get("binding"), record.get("output_sha256")])


def saved_receipts(folder):
    records, damaged = saved_records(folder)
    receipts = {name: record for name, record in records.items() if name == receipt_name(record)}
    damaged.update((name, f"Model run receipt does not match its name: {folder / name}.json")
                   for name in records.keys() - receipts.keys())
    return receipts, damaged


def submitted_receipts(paths):
    """The ledger contains the receipt of every submitted result."""
    payloads = (load_json(path).get("payload") or {} for path in listed(paths["events"], ".json"))
    runs = [payload["model_run"] for payload in payloads if payload.get("model_run")]
    return {receipt_name(run): run for run in runs}


def worker_notes(paths, plan, state, baseline, assurance, receipts):
    """What the next advise, review or work request for each node would receive."""
    folder, closed, proven = paths["meta"] / "model-runs" / "notes", False, {}
    for record in receipts.values():
        if record.get("continuation_notes"):
            outputs = proven.setdefault(canonical_sha256(record["binding"]), {})
            outputs[record["output_sha256"]] = canonical_sha256(record["continuation_notes"])
    try:
        os.stat(os.path.join(folder, "."))
    except FileNotFoundError:
        pass  # Each index that a receipt needs gets an entry of its own.
    except OSError as exc:
        # Nothing in it can be opened. Say so once, not for every node and operation.
        closed = True
        yield {"node": None, "unreadable": f"Cannot open {folder}: {exc.strerror}"}
    for nid in (None, *(node["id"] for node in plan["nodes"])):
        guard = (task_mutation_guard(plan, state, nid, baseline, assurance) if nid
                 else context_identity(plan, state)["id"])
        for entry in visible_notes(paths, plan, state, nid, guard, baseline, assurance, proven=proven):
            if not closed or "output_sha256" in entry:
                yield {"node": nid, **entry}


def unsubmitted_checks(paths, plan, state, baseline, assurance, receipts, submitted):
    """The notes and failed checks of every verified Check result that answers its node as it is now.

    `audit` accepts no others. `refused` tells why it would not accept this one either, but its findings retire all
    the same. The receipt keeps them when the result file is gone. A receipt of 5.3 has no failed checks, and its
    version must be proven.
    """
    frontier, ledger = implementation_frontier(paths), Ledger(paths, plan, state)
    checks = {node["id"]: locate(paths, audit_binding(plan, state, node["id"], baseline, assurance, frontier), plan=plan,
                                 state=state, frontier=frontier, older=(), ledger=ledger) for node in plan["nodes"]}
    folder = paths["meta"] / "model-runs" / "checks"
    saved, damaged = saved_records(folder, RESULT)
    candidates = {check.candidate.stem: nid for nid, check in checks.items()}
    for name, problem in damaged.items():
        yield {"node": candidates.get(name.partition(".")[0]), "operation": "audit", "unreadable": problem}
    results, proven = {}, {record["output_sha256"] for record in (*receipts.values(), *submitted.values())}
    for name, result in saved.items():
        digest, target = canonical_sha256(result), str(result.get("target"))
        results[digest] = result
        if digest not in proven and target in checks:
            yield {"node": target, "operation": "audit", "unreadable": f"No receipt proves {folder / name}.json"}

    current = {canonical_sha256(check.binding): nid for nid, check in checks.items()}
    for name, record in receipts.items():
        nid, digest = current.get(canonical_sha256(record["binding"])), record["output_sha256"]
        if not nid:
            continue
        entry = {"node": nid, "operation": "audit", "output_sha256": digest}
        try:
            load_receipt(paths, record["binding"], digest)
        except UNREADABLE as exc:
            yield {**entry, "unreadable": str(exc)}
            continue
        record = next(checks[nid].receipts(record), None)
        if not record:
            continue
        # The digest proves the result file, so it goes first.
        result = results.get(digest)
        notes = (result or record).get("continuation_notes", [])
        failed = failed_checks(result) if result else record.get("failed_checks")
        if failed is None:
            entry["unreadable"] = "Its result file is not available, so its failed checks are unknown"
        problem = result and refusal(paths, plan, state, nid, result)
        if problem:
            entry["refused"] = {"output_sha256": entry.pop("output_sha256"), "reason": problem}
        if notes or failed or failed is None:
            yield {**entry, "notes": notes, **({"failed_checks": failed} if failed else {})}
