"""Derive assurance from recorded checks. No model supplies a trust grade."""

from collections import defaultdict, deque

# Each tuple runs from weakest to strongest. Failed or self-audited claims
# never reach the closing manifest. A waiver can only lower a component.
LEVELS = {
    "independence": ("unverified", "self_audited", "human_signed", "independent"),
    "strength": ("waived", "review_only", "exec_verified", "formal_plus_exec"),
    "freshness": ("refuted_or_expired", "stale", "fresh"),
}


def meet(*profiles):
    """Take the minimum on each axis, including across incomparable results."""
    return {axis: min((p[axis] for p in profiles), key=order.index) for axis, order in LEVELS.items()}


def judgment_only(node, specs):
    """An execution for one obligation does not cover the other obligations."""
    return [criterion["id"] for criterion in node["acceptance_criteria"]
            if criterion.get("judgment_only") or any(
                "probe" not in spec and criterion["id"] in spec["criteria"] for spec in specs)]


def claim(node, specs, event, probes, exceptions, upstream, audit_sha256):
    """Only a recorded acceptance check for this criterion earns formal credit."""
    nid = node["id"]
    judgment = judgment_only(node, specs)
    formal = {row["check"] for row in event["payload"].get("lean_acceptance", []) if row["passed"]}
    criteria = {}
    for criterion in node["acceptance_criteria"]:
        cid = criterion["id"]
        strength = "formal_plus_exec" if f"coverage evidence {nid}/{cid}" in formal else "exec_verified"
        if cid in judgment:
            strength = "review_only"
        criteria[cid] = {"independence": "human_signed" if exceptions else "independent",
                         "strength": "waived" if exceptions else strength, "freshness": "fresh"}
    owners = {e["verification"]["reuse"].split("/")[0] for e in node["required_evidence"]
              if "reuse" in e["verification"]}
    return {"probes": probes, "judgment_only": judgment, "audit_sha256": audit_sha256,
            "audit_event": event["id"], "exceptions": exceptions, "upstream": upstream,
            "trust_dependencies": sorted((upstream.keys() | owners) - {nid}), "criteria": criteria}


def propagate(nodes, assumptions):
    """Apply assumption triggers only to linked claims, then meet over the graph.

    Reuse and validation links need not follow task order. The worklist reaches
    a fixed point even for cycles because every change lowers a finite grade.
    """
    for row in assumptions:
        for nid in row["linked_nodes"]:
            if nid not in nodes:  # A legacy scoping note may point at an alternative.
                continue
            node = nodes[nid]
            owner = row["validation_node"]
            if row["status"] == "probe_reviewed" and owner != nid:
                node["trust_dependencies"] = sorted({*node["trust_dependencies"], owner})
            if row["status"] in {"stale", "expired", "refuted"}:
                freshness = "stale" if row["status"] == "stale" else "refuted_or_expired"
                for grade in node["criteria"].values():
                    if grade["freshness"] == "fresh" or freshness == "refuted_or_expired":
                        grade["freshness"] = freshness
    consumers = defaultdict(list)
    for nid, node in nodes.items():
        node["trust"] = meet(*node["criteria"].values())
        for dep in node["trust_dependencies"]:
            consumers[dep].append(nid)
    pending = deque(nodes)
    while pending:
        source = pending.popleft()
        for nid in consumers[source]:
            node = nodes[nid]
            combined = meet(node["trust"], nodes[source]["trust"])
            if combined != node["trust"]:
                node["trust"] = combined
                pending.append(nid)
    for node in nodes.values():
        inherited = [nodes[nid]["trust"] for nid in node["trust_dependencies"]]
        for cid, grade in node["criteria"].items():
            node["criteria"][cid] = meet(grade, *inherited)
        node["strength"] = {"waived": "accepted_with_exceptions", "review_only": "review_only"}.get(
            node["trust"]["strength"], "execution_and_review")
    return meet(*(node["trust"] for node in nodes.values()))
