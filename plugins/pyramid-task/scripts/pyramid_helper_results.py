"""Join explicitly named helper outputs locally without making an acceptance decision."""
from pathlib import Path

from pyramid_errors import PyramidError
from pyramid_files import load_json, project_lock
from pyramid_graph import node_map
from pyramid_model_receipts import check_observation, helper_path, run_binding, verified_run
from pyramid_state import canonical_sha256, require_active, task_mutation_guard
from pyramid_storage import load_assurance_bundle, load_project


def collect(paths, host, nid, files):
    outputs = [Path(p).expanduser().resolve() for p in files]
    if len(outputs) != len(set(outputs)):
        raise PyramidError("Provide each independent helper output once")
    with project_lock(paths):
        _, plan, state = load_project(paths["root"])
        require_active(state, "collect helper results")
        node = node_map(plan).get(nid)
        if not node or plan.get("model_policy", {}).get("host") != host:
            raise PyramidError("Select the current node and model host")
        _, baseline, assurance = load_assurance_bundle(paths, plan)
        guard = task_mutation_guard(plan, state, nid, baseline, assurance)
        items = []
        for path in outputs:
            artifact = load_json(path)
            index = load_json(helper_path(paths, path))
            saved = index.get("model_run")
            if (index.get("schema") != "pyramid-helper-output-v1" or not isinstance(saved, dict)
                    or not isinstance(saved.get("binding"), dict) or not isinstance(index.get("prompt_sha256"), str)
                    or len(index["prompt_sha256"]) != 64):
                raise PyramidError("Invalid helper output index")
            op = saved["binding"].get("operation")
            if (op not in ("review", "advise") or saved.get("schema") != "pyramid-model-run-v1"
                    or saved["binding"] != run_binding(plan, op, node, guard, state=state)
                    or saved.get("output_sha256") != canonical_sha256(artifact)
                    or not saved.get("stage_context_sha256")):
                raise PyramidError("Helper output or task guard changed. Refresh the current packet.")
            check_observation(saved["binding"], saved.get("observation"))
            verified_run(paths, plan, op, artifact, node, guard)
            items.append({"model_run": saved, "prompt_sha256": index["prompt_sha256"], "result": artifact})
    return {"schema": "pyramid-helper-results-v1", "node": nid, "advisory_only": True,
            "same_context": len({i["model_run"]["stage_context_sha256"] for i in items}) == 1,
            "same_prompt": len({i["prompt_sha256"] for i in items}) == 1,
            "results": items}
