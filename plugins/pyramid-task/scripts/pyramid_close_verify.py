"""Deterministic replay of a probe plan's close gate. Never execute project code."""
from __future__ import annotations

from pyramid_coverage_io import coverage_status
from pyramid_coverage_planning import repository_coverage_blockers
from pyramid_errors import PyramidError
from pyramid_files import history_read, listed, load_json
from pyramid_graph import node_map
from pyramid_probe_gate import assumptions, trust_manifest, upstream
from pyramid_probe_spec import has_probes, reused_producers
from pyramid_proof_io import _proof_errors
from pyramid_state import completion_errors, lifecycle_status
from pyramid_storage import (event_chain_validation_errors, implementation_frontier,
                             load_assurance_bundle, load_project)
from pyramid_verification import contracts, digest


def verified_against(root, plan, state, nid, audit):
    """Bind normalized proof runs and local criteria, including consumers of reused runs."""
    from pyramid_probe import execution_summary

    node = node_map(plan)[nid]
    runs = {entry["requirement"]: entry["run"] for entry in audit["proofs"]}
    endorsements = {row["requirement"]: row["proof_id"] for row in audit.get("evidence_bundle", [])}
    executions = {spec["requirement"]: execution_summary(root, plan, state, spec, endorsements[spec["requirement"]])
                  for spec in contracts(plan, nid) if "probe" in spec}
    return {
        "criteria_sha256": digest([node["acceptance_criteria"], node["required_evidence"],
                                   node.get("contract"), node.get("lean_spec")]),
        "scoped_inputs_sha256": digest({key: run["inputs_sha256"] for key, run in runs.items()}),
        "environment_sha256": digest({key: run["environment"] for key, run in runs.items()}),
        "executions": executions,
    }


def closure_checks(paths, plan, state, baseline, assurance):
    policy = repository_coverage_blockers(paths["root"], plan)
    lines = coverage_status(paths, plan, state, policy_blockers=policy)
    errors = policy + completion_errors(plan, state, baseline, assurance, implementation_frontier(paths), lines)
    errors.extend(_proof_errors(paths, plan, state))
    return errors, lines


def current_manifest(paths, plan, state, lines):
    ref = lines["current"]["evidence_ref"] if isinstance(plan.get("coverage_gate"), dict) else None
    return trust_manifest(paths["root"], plan, state, line_coverage_ref=ref)


def confirm_manifest(paths, plan, state, baseline, assurance, lines, manifest):
    """Repeat after report construction, including policy changes on an ungated plan."""
    errors, latest = closure_checks(paths, plan, state, baseline, assurance)
    if errors or lines != latest or current_manifest(paths, plan, state, latest) != manifest:
        raise PyramidError("Evidence changed during closure. " + " ".join(errors))


def _anchor(paths, state):
    """Check the report against its completion event and the hash chain up to the current head."""
    name = state["lifecycle"]["completion_report"]
    path = paths["root"] / name
    if (path.parent != paths["reports"] or path.resolve() != path
            or not path.is_file() or event_chain_validation_errors(paths)):
        raise PyramidError("Invalid completion report path or event chain")
    report = load_json(path)
    manifest = report.get("trust_manifest")
    if not isinstance(manifest, dict):
        raise PyramidError("This report has no trust manifest")
    expected = manifest.get("close_verify_digest")
    if not expected or digest({k: v for k, v in manifest.items() if k != "close_verify_digest"}) != expected:
        raise PyramidError("Completion manifest digest mismatch")
    events = (load_json(event) for event in listed(paths["events"], ".json"))
    commits = [e for e in events if e["type"] == "plan.completed" and e["payload"].get("report_json") == name]
    if len(commits) != 1 or commits[0]["payload"].get("close_verify_digest") != expected:
        raise PyramidError("Completion event does not anchor this manifest")
    return expected


def _freshness(paths, plan, state):
    """Only direct evidence changes require recollection. Hold dependent claims separately."""
    nodes = node_map(plan)
    selected = sorted(key for key, node in nodes.items() if node["selection"] == "primary")
    rows, deps = {}, {}
    for nid in selected:
        passed = state["nodes"][nid]["verification"] == "passed"
        blockers = _proof_errors(paths, plan, state, {nid}, _historical=True) if passed else []
        rows[nid] = {"status": ("stale" if blockers else "current") if passed else "unverified",
                     "blockers": blockers, "dependencies": [], "assumptions": []}
        deps[nid] = set(upstream(plan, state, nid)) | reused_producers(nodes[nid])
    for item in assumptions(paths["root"], plan, state):
        if item["status"] not in ("expired", "stale", "refuted"):
            continue
        for nid in item["linked_nodes"]:
            if nid in rows:
                rows[nid]["assumptions"].append(item["id"])
                if item["effect"] == "invalidating":
                    rows[nid]["status"] = "stale"
    unavailable = {nid for nid, row in rows.items() if row["status"] != "current"}
    while True:
        blocked = {nid for nid in selected if deps[nid] & unavailable} - unavailable
        if not blocked:
            break
        unavailable.update(blocked)
        for nid in blocked:
            rows[nid]["status"] = "blocked"
    for nid in selected:
        rows[nid]["dependencies"] = sorted(deps[nid] & unavailable)
        if rows[nid]["status"] == "current" and rows[nid]["assumptions"]:
            rows[nid]["status"] = "review_scope"
    return rows


def close_verify(project, expected=None):
    """Re-evaluate local evidence without rewriting an audit, a completion or its report."""
    with history_read(project):
        paths, plan, state = load_project(project, recover=False)
        lifecycle = lifecycle_status(state)
        if not has_probes(plan) or lifecycle not in ("active", "completed"):
            raise PyramidError("close-verify requires an active or completed plan with execution probes")
        _, baseline, assurance = load_assurance_bundle(paths, plan)
        errors, lines = closure_checks(paths, plan, state, baseline, assurance)
        nodes = _freshness(paths, plan, state)
        anchor = _anchor(paths, state) if lifecycle == "completed" else None
        if any(row["status"] not in ("current", "review_scope") for row in nodes.values()) and not errors:
            errors.append("The recorded evidence is no longer current")
        current = None
        if not errors:
            try:
                manifest = current_manifest(paths, plan, state, lines)
                confirm_manifest(paths, plan, state, baseline, assurance, lines, manifest)
                current = manifest["close_verify_digest"]
            except PyramidError as exc:
                errors.append(str(exc))
        if current and anchor and current != anchor:
            errors.append("Current trust manifest differs from the completed verdict")
        if expected is not None and expected != current:
            errors.append("Expected close digest does not match the current verdict")
        return {"schema": "pyramid-close-verify-v1", "lifecycle": lifecycle, "ready": not errors,
                "nodes": nodes, "blockers": errors, "close_verify_digest": current,
                "completion_digest": anchor,
                "commit_trailer": None if errors else f"Pyramid-Close-Verify: {current}"}


def add_commands(sub):
    from pyramid_cli_options import add_json, add_project
    parser = sub.add_parser("close-verify", help="Recheck current evidence and the completion digest without writing")
    add_project(parser)
    parser.add_argument("--expect-digest", help="Require a match with an independently recorded digest")
    add_json(parser)


def run(args):
    result = close_verify(args.project, args.expect_digest)
    return result, int(not result["ready"])
