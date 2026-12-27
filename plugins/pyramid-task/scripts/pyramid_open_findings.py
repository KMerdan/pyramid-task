"""List the worker findings that a decision retires, so nobody decides without them.

A finding is open until an accepted result contains it or its subject changes. The preview of a model change
lists all of them. The report of a Check names those of the other results of its version, because `audit` takes
only one of them. Whatever cannot be read gets an entry of its own and hides nothing else.
"""
import os
import re

from pyramid_audit_rules import refusal
from pyramid_check_holds import audit_binding, locate
from pyramid_check_legacy import Ledger
from pyramid_errors import PyramidError, described, sentences
from pyramid_files import listed, load_json, project_lock
from pyramid_model_receipts import failed_checks, kept_name, load_receipt, receipt_path
from pyramid_stage_context import visible_notes
from pyramid_state import canonical_sha256, context_identity, task_mutation_guard
from pyramid_storage import implementation_frontier, load_assurance_bundle, load_project

UNREADABLE = (PyramidError, OSError)
# A result or receipt, or an earlier one that another Check would have replaced.
SAVED = re.compile(r"[a-f0-9]{64}(\.[a-f0-9]{16})?")


def open_findings(paths, plan, state):
    """Each finding with its node and operation. No node means the whole intent, or a file that names none."""
    _, baseline, assurance = load_assurance_bundle(paths, plan)
    receipts, damaged = saved_receipts(paths["meta"] / "model-runs")
    submitted = submitted_receipts(paths)
    checks = current_checks(paths, plan, state, baseline, assurance, [node["id"] for node in plan["nodes"]])
    found = [*worker_notes(paths, plan, state, baseline, assurance, receipts),
             *(entry for entry, _ in unsubmitted_checks(paths, plan, state, checks, receipts, submitted))]
    # The ledger keeps what a submitted result said. Every other damaged receipt can hide a finding.
    reported = " ".join(entry.get("unreadable", "") for entry in found)
    found += ({"node": None, "unreadable": problem} for name, problem in damaged.items()
              if name not in submitted and name not in reported)
    return sorted(found, key=lambda entry: [entry.get(key) or "" for key in ("node", "operation", "output_sha256")]
                  + [entry.get("refused", {}).get("output_sha256", ""), entry.get("unreadable", "")])


def saved_records(folder):
    """The records of a folder and the problems with those that cannot be read, by name."""
    records, damaged = {}, {}
    for path in listed(folder, ".json"):
        if SAVED.fullmatch(path.stem):
            try:
                records[path.stem] = load_json(path)
            except UNREADABLE as exc:
                damaged[path.stem] = str(exc)
    return records, damaged


def receipt_name(record):
    return canonical_sha256([record.get("binding"), record.get("output_sha256")])


def saved_receipts(folder):
    """The latest receipt of each result, and the problems with any receipt, also with an earlier one beside it."""
    records, damaged = saved_records(folder)
    names = {name: receipt_name(record) for name, record in records.items()}
    damaged.update((name, f"Model run receipt does not match its name: {folder / name}.json")
                   for name, latest in names.items() if name not in (latest, kept_name(latest, records[name])))
    return {name: records[name] for name, latest in names.items() if name == latest}, damaged


def submitted_receipts(paths):
    """The ledger contains the receipt of every submitted result. An equal later result can have taken its name."""
    payloads = (load_json(path).get("payload") or {} for path in listed(paths["events"], ".json"))
    submitted, folder = {}, paths["meta"] / "model-runs"
    for run in (payload["model_run"] for payload in payloads if payload.get("model_run")):
        name = receipt_name(run)
        earlier = kept_name(name, run)
        submitted[earlier if (folder / f"{earlier}.json").exists() else name] = run
    return submitted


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


def current_checks(paths, plan, state, baseline, assurance, nodes):
    """Each node with its present version and the binding of its next Check, but without its stops."""
    frontier, ledger = implementation_frontier(paths), Ledger(paths, plan, state)
    return {nid: locate(paths, audit_binding(plan, state, nid, baseline, assurance, frontier), plan=plan, state=state,
                        frontier=frontier, older=(), ledger=ledger) for nid in nodes}


def unsubmitted_checks(paths, plan, state, checks, receipts, submitted):
    """The notes and failed checks of every verified Check result that answers its node as it is now, and its files.

    `audit` accepts no others. `refused` tells why it would not accept this one either, but its findings retire all
    the same. The receipt keeps them when the result file is gone. A receipt of 5.3 has no failed checks, and its
    version must be proven.
    """
    folder = paths["meta"] / "model-runs" / "checks"
    saved, damaged = saved_records(folder)
    candidates = {check.candidate.stem: nid for nid, check in checks.items()}
    for name, problem in damaged.items():
        yield {"node": candidates.get(name.partition(".")[0]), "operation": "audit",
               "unreadable": problem}, [folder / f"{name}.json"]
    proven = {record["output_sha256"] for record in (*receipts.values(), *submitted.values())}
    results, files = {}, {}
    for name, result in saved.items():
        path, digest, target = folder / f"{name}.json", canonical_sha256(result), str(result.get("target"))
        results[digest] = result
        files.setdefault(digest, []).append(path)
        if digest not in proven and target in checks:
            yield {"node": target, "operation": "audit", "unreadable": f"No receipt proves {path}"}, [path]

    current = {canonical_sha256(check.binding): nid for nid, check in checks.items()}
    for record in receipts.values():
        nid, digest = current.get(canonical_sha256(record["binding"])), record["output_sha256"]
        if not nid:
            continue
        entry = {"node": nid, "operation": "audit", "output_sha256": digest}
        receipt = receipt_path(paths, record["binding"], digest)
        try:
            load_receipt(paths, record["binding"], digest)
        except UNREADABLE as exc:
            yield {**entry, "unreadable": str(exc)}, [receipt]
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
            yield {**entry, "notes": notes, **({"failed_checks": failed} if failed else {})}, files.get(digest, [receipt])


def beside_findings(paths, reports):
    """Add to the report of each Check, by node, what the other results of its version found.

    `audit` takes only one of them. Nothing here changes what a report allows, whatever cannot be read.
    """
    due = {nid: report for nid, report in reports.items() if report.get("status") not in ("running", "superseded")}
    if not due:
        return reports
    others, problem = {nid: [] for nid in due}, None
    try:
        with project_lock(paths):
            for nid, files, text in other_findings(paths, due):
                told = " ".join([*due[nid].get("blockers", ()), due[nid].get("reason", "")])
                if not any(str(path) in told for path in files):
                    others[nid].append(text)
    except Exception as exc:
        problem = f"Cannot list every other result of this version. {described(exc)}"
    advice = "Inspect them before you submit a result, because that retires the others"
    return {**reports, **{nid: {**due[nid], "reason": sentences(due[nid].get("reason"), *texts, texts and advice, problem)}
                          for nid, texts in others.items() if texts or problem}}


def other_findings(paths, reports):
    """What the preview lists for these nodes beside the result of each report, as a text with its node and files."""
    _, plan, state = load_project(paths["root"])
    if "model_policy" not in plan:
        return
    _, baseline, assurance = load_assurance_bundle(paths, plan)
    checks = current_checks(paths, plan, state, baseline, assurance, reports.keys() & state["nodes"].keys())
    for nid, run in ((nid, report["model_run"]) for nid, report in reports.items() if "model_run" in report):
        if nid in checks and (run["binding"] != checks[nid].binding or not any(checks[nid].receipts(run))):
            del checks[nid]  # The node has changed since. Its next report names what concerns it then.
    receipts, _ = saved_receipts(paths["meta"] / "model-runs")
    for entry, files in unsubmitted_checks(paths, plan, state, checks, receipts, submitted_receipts(paths)):
        nid, refused = entry["node"], entry.get("refused", {})
        digest = entry.get("output_sha256") or refused.get("output_sha256")
        if nid not in checks or digest and digest == reports[nid].get("model_run", {}).get("output_sha256"):
            continue
        failed = ", ".join(str(check.get("id")) for check in entry.get("failed_checks", ()))
        found = f"has findings: {files[0]}" if "notes" in entry else "cannot be used"
        yield nid, files, sentences(f"Another result of this version {found}", failed and f"Failed checks: {failed}",
                                   entry.get("unreadable"), refused and f"It would be refused: {refused['reason']}")
