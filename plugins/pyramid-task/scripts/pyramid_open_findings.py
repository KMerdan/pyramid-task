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
from pyramid_stage_context import DEFAULT_CONTEXT_BYTES, visible_notes
from pyramid_stage_dispatch import active_binding
from pyramid_state import canonical_sha256, context_identity, task_mutation_guard
from pyramid_storage import implementation_frontier, load_assurance_bundle, load_project

UNREADABLE = (PyramidError, OSError)
# A result or receipt, or an earlier one that another Check would have replaced.
SAVED = re.compile(r"[a-f0-9]{64}(\.[a-f0-9]{16})?")


def preview_findings(paths, plan, state):
    """Each finding with its node and operation. No node means the whole intent, or a file that names none."""
    _, baseline, assurance = load_assurance_bundle(paths, plan)
    receipts, damaged = saved_receipts(paths["meta"] / "model-runs")
    submitted = submitted_receipts(paths)
    checks = current_checks(paths, plan, state, baseline, assurance, [node["id"] for node in plan["nodes"]])
    unmatched = []
    found = list(worker_notes(paths, plan, state, baseline, assurance, receipts))
    for entry, _ in unsubmitted_checks(paths, plan, state, checks, receipts, submitted, damaged):
        (unmatched if entry.pop("unmatched", False) else found).append(entry)
    # The ledger keeps what a submitted result said. Every other damaged receipt can hide a finding.
    reported = " ".join(entry.get("unreadable", "") for entry in found)
    found += ({"node": None, "unreadable": problem} for name, problem in damaged.items()
              if name not in submitted and name not in reported)
    found.sort(key=lambda entry: [entry.get(key) or "" for key in ("node", "operation", "output_sha256")]
               + [entry.get("refused", {}).get("output_sha256", ""), entry.get("unreadable", "")])
    return {"dropped_notes": found, **({"unmatched_check_files": unmatched} if unmatched else {})}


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
    checks = {}
    for nid in nodes:
        binding = audit_binding(plan, state, nid, baseline, assurance, frontier, project=paths["root"])
        checks[nid] = locate(paths, binding, frontier=frontier, older=(), ledger=ledger)
    return checks


def unsubmitted_checks(paths, plan, state, checks, receipts, submitted, receipt_damage):
    """Open findings and the files that prove them, including refused results of the current binding.

    A matching 5.3 receipt may still lack proof from the ledger or the packet. Keep its findings
    visible for inspection. Only a matching submission can show the result was recorded here.
    """
    folder = paths["meta"] / "model-runs" / "checks"
    saved, damaged = saved_records(folder)
    proven = {record["output_sha256"] for record in (*receipts.values(), *submitted.values())}
    results, files = {}, {}
    for name, result in sorted(saved.items()):
        path, digest = folder / f"{name}.json", canonical_sha256(result)
        results[digest] = result
        files.setdefault(digest, []).append(path)
    for digest, result in results.items():
        target = str(result.get("target"))
        if digest not in proven and target in checks:
            receipt = receipt_path(paths, checks[target].binding, digest)
            locations = ", ".join(map(str, files[digest]))
            problem = sentences(f"No receipt proves {locations}", receipt_damage.get(receipt.stem))
            yield {"node": target, "operation": "audit", "unreadable": problem}, files[digest]

    current = {canonical_sha256(check.binding): nid for nid, check in checks.items()}
    missing = {}
    for name, record in receipts.items():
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
        check = checks[nid]
        current_receipt = next(check.receipts(record), None)
        if current_receipt is None:
            if submitted.get(name) == record:
                continue  # A submitted 5.4 result also accounts for an identical earlier finding.
            legacy = check.refused_legacy(record)
            if not legacy:
                continue
            if legacy != record:
                name = kept_name(name, legacy)
                receipt = receipt.with_name(name + ".json")
            if submitted.get(name) == legacy:
                continue
            record = legacy
        else:
            record = current_receipt
        # The digest proves the result file, so it goes first.
        result = results.get(digest)
        notes = (result or record).get("continuation_notes", [])
        failed = failed_checks(result) if result else record.get("failed_checks")
        if failed is None:
            entry["unreadable"] = "Its result file is not available, so its failed checks are unknown"
        sources = files.get(digest, [receipt])
        problem = (check.ledger.unproven(nid) if current_receipt is None
                   else result and refusal(paths, plan, state, nid, result, receipt=record))
        if problem:
            entry["refused"] = {"output_sha256": entry.pop("output_sha256"), "reason": problem}
            if current_receipt is None:
                entry["refused"]["file"] = str(sources[0])
        entry["notes"] = notes
        if failed:
            entry["failed_checks"] = failed
        if not result:
            missing[digest] = entry, sources, record
        elif notes or failed or current_receipt is None:
            yield entry, sources
    if damaged:
        yield from damaged_outputs(paths, folder, checks, missing, damaged)
    for entry, sources, _ in missing.values():
        if entry["notes"] or entry.get("failed_checks") or "unreadable" in entry or "refused" in entry:
            yield entry, sources


def automatic_names(paths, checks, missing):
    """Recognize an automatic filename only if we can reconstruct its first packet."""
    for nid in sorted({entry["node"] for entry, _, _ in missing.values()}):
        try:
            _, packet = active_binding(paths["root"], "audit", nid, DEFAULT_CONTEXT_BYTES)
        except UNREADABLE:
            continue
        digest = canonical_sha256(packet)
        for path in checks[nid].automatic_outputs(packet):
            yield path.stem, (nid, digest)


def damaged_outputs(paths, folder, checks, missing, damaged):
    """Match kept copies by digest first. A bare filename alone cannot distinguish two missing results."""
    names = {check.candidate.stem: (nid, None) for nid, check in checks.items()}
    if any("." not in name and name not in names for name in damaged):
        names.update(automatic_names(paths, checks, missing))
    paired = set()
    for name in sorted(damaged, key=lambda name: ("." not in name, name)):
        base, _, suffix = name.partition(".")
        problem, (nid, packet) = damaged[name], names.get(base, (None, None))
        matches = []
        for digest, (entry, _, run) in missing.items():
            if suffix:
                if digest.startswith(suffix) and nid in (None, entry["node"]):
                    matches.append(digest)
                continue
            if entry["node"] != nid or (base, digest) in paired:
                continue
            recovery = run.get("context_recovery")
            sent = recovery.get("base_context_sha256") if isinstance(recovery, dict) else run.get("stage_context_sha256")
            if packet is None or packet == sent:
                matches.append(digest)
        if len(matches) == 1:
            digest, = matches
            paired.add((base, digest))
            entry = missing[digest][0]
            entry["unreadable"] = sentences(problem, entry.get("unreadable"))
        else:
            warning = {"node": nid, "operation": "audit", "unreadable": problem}
            if matches:
                warning["unmatched"] = True
                warning["unreadable"] = sentences(problem, "Several receipts could belong to this file")
            yield warning, [folder / f"{name}.json"]


def beside_findings(paths, reports):
    """Add to the report of each Check, by node, what the other results of its version found.

    `audit` takes only one of them. Nothing here changes what a report allows, whatever cannot be read.
    """
    due = {nid: report for nid, report in reports.items() if report.get("status") not in ("running", "superseded")}
    if not due:
        return reports
    others, problem = {nid: [] for nid in due}, None
    refused = {}
    try:
        with project_lock(paths):
            for nid, files, text, legacy in other_findings(paths, due):
                if legacy:
                    refused.setdefault(nid, []).append(legacy)
                told = " ".join([*due[nid].get("blockers", ()), due[nid].get("reason", "")])
                if legacy or not any(str(path) in told for path in files):
                    others[nid].append(text)
    except Exception as exc:
        problem = f"Cannot list every other result of this version. {described(exc)}"
    updated = dict(reports)
    for nid, texts in others.items():
        if texts or problem:
            advice = "Inspect them before you submit a result" if texts else None
            updated[nid] = {**due[nid], "reason": sentences(due[nid].get("reason"), *texts, advice, problem)}
            if nid in refused:
                updated[nid]["refused"] = refused[nid]
    return updated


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
    receipts, damaged = saved_receipts(paths["meta"] / "model-runs")
    for entry, files in unsubmitted_checks(paths, plan, state, checks, receipts, submitted_receipts(paths), damaged):
        nid, refused = entry["node"], entry.get("refused", {})
        digest = entry.get("output_sha256") or refused.get("output_sha256")
        if nid not in checks or digest and digest == reports[nid].get("model_run", {}).get("output_sha256"):
            continue
        failed = ", ".join(str(check.get("id")) for check in entry.get("failed_checks", ()))
        legacy = None
        if "file" in refused:
            legacy = {**refused, **{k: entry[k] for k in ("notes", "failed_checks", "unreadable") if k in entry}}
            found = f"Refused 5.3.0 Check: {files[0]}"
        elif "notes" in entry:
            found = f"Another result of this version has findings: {files[0]}"
        else:
            found = "A saved Check file cannot be verified"
        text = sentences(found, failed and f"Failed checks: {failed}", entry.get("unreadable"),
                         refused and f"It would be refused: {refused['reason']}")
        yield nid, files, text, legacy
