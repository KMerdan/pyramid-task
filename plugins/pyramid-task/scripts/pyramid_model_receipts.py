"""Bind accepted host outputs to the active intent, operation and scoped guard."""
from pyramid_errors import PyramidError
from pyramid_files import load_json, write_json
from pyramid_model_policy import route
from pyramid_results import continuation_errors
from pyramid_state import canonical_sha256


def run_binding(plan, operation, node=None, guard=None, *, state=None):
    # Leave the original 5.3 binding byte-for-byte intact until the first switch.
    generation = (state or {}).get("selection_generation")
    return {
        **({"selection_generation": generation} if generation else {}),
        **route(plan["model_policy"], operation, node),
        "operation": operation,
        "plan_id": plan["plan_id"],
        "policy_sha256": canonical_sha256(plan["model_policy"]),
        "node": node["id"] if node else None,
        "guard": guard,
    }


def receipt_path(paths, binding, digest):
    key = canonical_sha256([binding, digest])
    return paths["meta"] / "model-runs" / (key + ".json")


def policy_marker(paths, plan_id):
    return paths["meta"] / "model-runs" / ("intent-" + canonical_sha256(plan_id) + ".json")


def check_observation(binding, observed):
    if not isinstance(observed, dict) or not all(isinstance(observed.get(k), str) and observed[k]
            for k in ("session", "turn", "effective", "requested")):
        raise PyramidError("Incomplete model host observation")
    requested = binding["model"]
    if observed["requested"] != requested:
        raise PyramidError("Host observation belongs to another requested model")
    if binding["host"] == "codex" and observed["effective"] != requested:
        raise PyramidError("Codex effective model differs from the selection")
    if binding["host"] == "claude" and observed["effective"] != binding["resolved"].removesuffix("[1m]"):
        raise PyramidError("Claude effective model differs from the selection")


def notes_path(paths, binding):
    return paths["meta"] / "model-runs" / "notes" / (canonical_sha256(binding) + ".json")


def save_notes(paths, receipt, peers):
    """Keep siblings the worker could not see. Sequential updates still replace or clear."""
    binding = receipt["binding"]
    digests = {entry["output_sha256"] for entry in peers
               if entry["operation"] == binding["operation"] and entry["notes"]}
    if receipt["continuation_notes"]:
        digests.add(receipt["output_sha256"])
    path = notes_path(paths, binding)
    if digests and not receipt["continuation_notes"]:
        return
    if len(digests) > 1:
        snapshots = {entry["output_sha256"]: entry["notes"] for entry in peers}
        snapshots[receipt["output_sha256"]] = receipt["continuation_notes"]
        write_json(path, {"schema": "pyramid-note-set-v1", "binding_sha256": canonical_sha256(binding),
                          "outputs": {d: canonical_sha256(snapshots[d]) for d in sorted(digests)}})
    else:
        write_json(path, receipt)


def read_notes(paths, binding, saved):
    grouped = saved.get("schema") == "pyramid-note-set-v1"
    if grouped:
        digests = saved.get("outputs")
        if (saved.get("binding_sha256") != canonical_sha256(binding) or not isinstance(digests, dict)
                or len(digests) < 2):
            raise PyramidError("Invalid parallel notes index")
    else:
        digests = [saved.get("output_sha256")]
        if saved.get("binding") != binding:
            raise PyramidError("Stage notes do not match their verified model run")
    for digest in digests:
        if not isinstance(digest, str) or len(digest) != 64:
            raise PyramidError("Invalid notes digest")
        record = load_json(receipt_path(paths, binding, digest))
        if (record.get("schema") != "pyramid-model-run-v1" or record.get("binding") != binding
                or record.get("output_sha256") != digest or not isinstance(record.get("continuation_notes"), list)
                or continuation_errors(record)
                or (grouped and canonical_sha256(record["continuation_notes"]) != digests[digest])
                or (not grouped and record["continuation_notes"] != saved.get("continuation_notes"))):
            raise PyramidError("Stage notes do not match their verified model run")
        check_observation(binding, record.get("observation"))
        yield {"operation": binding["operation"], "output_sha256": digest, "notes": record["continuation_notes"]}


def helper_path(paths, output):
    # Preserve distinct observations even when two reviewers return identical JSON.
    return paths["meta"] / "model-runs" / "helpers" / (canonical_sha256(str(output)) + ".json")


def current_worker_notes(paths, plan, nid, guard, state):
    """Only verified, same-scope intermediate findings can cross a worker boundary."""
    node = next((n for n in plan["nodes"] if n["id"] == nid), None)
    notes = []
    for operation in (("advise", "review", "work") if node else ("advise", "review")):
        binding = run_binding(plan, operation, node, guard, state=state)
        path = notes_path(paths, binding)
        if not path.exists():
            continue
        notes.extend(read_notes(paths, binding, load_json(path)))
    return notes


def record_run(paths, binding, output, observation, *, stage_context_sha256=None, notes=None, recovery=None, lean=None,
               retry_approval=None):
    check_observation(binding, observation)
    if binding["operation"] == "plan":
        # The caller holds the project lock. Keep retries on the original choices
        # and detect a stripped policy even before the first canonical plan exists.
        marker = policy_marker(paths, binding["plan_id"])
        policy = output["model_policy"]
        if marker.exists() and load_json(marker) != policy:
            raise PyramidError("The model selections for this intent have already been confirmed")
        write_json(marker, policy)
    digest = canonical_sha256(output)
    record = {"schema": "pyramid-model-run-v1", "binding": binding,
              "output_sha256": digest, "observation": observation}
    if retry_approval is not None:
        record["retry_approval"] = retry_approval
    if stage_context_sha256 is not None:
        record["stage_context_sha256"] = stage_context_sha256
    if lean is not None:
        record["lean"] = lean
    if recovery is not None:
        record["context_recovery"] = recovery
    if notes is not None:
        record["continuation_notes"] = notes
    write_json(receipt_path(paths, binding, digest), record)
    return record


def verified_run(paths, plan, operation, output, node=None, guard=None):
    if (operation in ("plan", "work", "audit", "expand", "replan") and isinstance(output, dict)
            and output.get("schema") == "pyramid-draft-v1"):
        raise PyramidError("Draft output cannot be submitted. Obtain a full-context result.")
    if operation == "plan":
        marker = policy_marker(paths, plan["plan_id"])
        if marker.exists() and load_json(marker) != plan.get("model_policy"):
            raise PyramidError("The candidate must preserve its confirmed model selections")
    if "model_policy" not in plan:
        return {}
    state = None if operation == "plan" else load_json(paths["state"])
    binding = run_binding(plan, operation, node, guard, state=state)
    digest = canonical_sha256(output)
    path = receipt_path(paths, binding, digest)
    if not path.is_file():
        raise PyramidError(f"Missing verified {binding['role']} output. Run models run --operation {operation} with the current packet.")
    record = load_json(path)
    if (record.get("schema") != "pyramid-model-run-v1" or record.get("binding") != binding
            or record.get("output_sha256") != digest):
        raise PyramidError("Model run receipt does not match the selected model and output")
    if operation in ("plan", "replan", "expand") and plan["model_policy"].get("lean"):
        report = record.get("lean")
        if not isinstance(report, dict) or not report.get("checks") or not report.get("contracts"):
            raise PyramidError("Missing Lean planning checks. Dispatch the selected planner again.")
        if plan["model_policy"].get("lean_acceptance"):
            checks = report.get("acceptance")
            scope = report.get("acceptance_scope")
            if (not isinstance(scope, dict) or not isinstance(scope.get("formal"), list)
                    or not isinstance(scope.get("standard"), dict) or not isinstance(checks, list)
                    or "lean_acceptance" not in output or bool(checks) != bool(scope["formal"])
                    or (not checks and not (plan["model_policy"]["lean_acceptance"] == "auto"
                        and scope["standard"]))
                    or any(not isinstance(c, dict) or c.get("passed") is not True for c in checks)):
                raise PyramidError("Missing or failed Lean acceptance checks")
        if operation == "expand" and report.get("base_sha256") != canonical_sha256(plan):
            raise PyramidError("Plan changed since Lean verification. Dispatch expansion again.")
    check_observation(binding, record.get("observation"))
    return {"model_run": record}
