"""Pure execution contract for the Python unittest probe adapter."""
from __future__ import annotations

import re
from pathlib import PurePosixPath

ADAPTER = "python-unittest-v1"
TARGET = re.compile(r"(?:[A-Za-z_][A-Za-z0-9_]*\.){2,}test[A-Za-z0-9_]*")
SHA = re.compile(r"[0-9a-f]{64}")


def _input(name):
    if (not isinstance(name, str) or not 1 <= len(name) <= 512
            or any(c in name for c in "\x00*?[]\\:") or not name.isprintable()):
        return False
    path = PurePosixPath(name)
    parts = path.as_posix().casefold().split("/")
    return (not path.is_absolute() and name == path.as_posix()
            and not {".", "..", ".git", ".pyramid", "__pycache__"}.intersection(parts)
            and not name.casefold().endswith((".pyc", ".pyo"))
            and ("docs", "tasks") not in zip(parts, parts[1:]))


def probe_errors(probe):
    """Require exact cases, bounded explicit inputs and locked test source."""
    if not isinstance(probe, dict) or set(probe) != {"adapter", "targets", "inputs", "protected"}:
        return ["probe requires exactly adapter, targets, inputs and protected"]
    if probe["adapter"] != ADAPTER:
        return [f"probe.adapter must be {ADAPTER}"]
    targets, inputs, protected = probe["targets"], probe["inputs"], probe["protected"]
    if (not isinstance(targets, list) or not 1 <= len(targets) <= 64
            or not all(isinstance(t, str) and len(t) <= 512 and TARGET.fullmatch(t) for t in targets)
            or len(set(targets)) != len(targets)):
        return ["probe.targets must name 1–64 distinct module.Case.test_method IDs"]
    if (not isinstance(inputs, list) or not 1 <= len(inputs) <= 256 or not all(map(_input, inputs))
            or len(set(i.casefold() for i in inputs)) != len(inputs)):
        return ["probe.inputs must name 1–256 distinct project files without globs or traversal"]
    if (not isinstance(protected, dict) or not protected or not set(protected).issubset(inputs)
            or not all(isinstance(v, str) and SHA.fullmatch(v) for v in protected.values())):
        return ["probe.protected must pin input files to lowercase SHA-256 digests"]
    for t in targets:
        source = t.rsplit(".", 2)[0].replace(".", "/") + ".py"
        if source not in protected:
            return [f"probe.protected must pin the test source {source}"]
    return []


def has_probes(plan):
    nodes = plan.get("nodes")
    return isinstance(nodes, list) and any(
        isinstance(ev.get("verification"), dict) and "probe" in ev["verification"]
        for node in nodes if isinstance(node, dict) and node.get("selection") == "primary"
        and isinstance(node.get("required_evidence"), list)
        for ev in node["required_evidence"] if isinstance(ev, dict))


def reused_producers(node):
    """Return direct reuse links, including intermediate consumers in a chain."""
    if node.get("selection") != "primary":
        return set()
    return {spec["reuse"].split("/", 1)[0] for ev in node.get("required_evidence", [])
            if (spec := ev.get("verification", {})).get("reuse")} - {node["id"]}


def placeholder(text):
    return (not isinstance(text, str) or not text.strip()
            or re.search(r"\b(TODO|TBD|FIXME)\b|\|\|\s*(true\b|:|exit\s+0\b)", text, re.I) is not None
            or text.strip().casefold().rstrip(".;") in {"", "true", "1=1", "1 == 1", "pass", "exit 0"})


_CONSTANT = re.compile(
    r"(?:assert(?:\s*\()?\s*|test\s+|return\s+)?(?:true|pass|exit\s+0|:|(?P<n>[0-9]+)\s*(?:==?|-eq)\s*(?P=n))",
    re.I)
_FORCED_SUCCESS = re.compile(
    r"(?:^|\|\||;|\n)\s*(?:\(\s*)?(?:(?:/usr)?/bin/)?(?:true|:|exit\s+0)(?=[\s);]|$)"
    r"|(?:^|\s)(?:--pass-?with-?no-?tests|--allow-no-tests|-DfailIfNoTests=false)(?=\s|$)",
    re.I)


def _vacuous(text):
    return placeholder(text) or bool(_CONSTANT.fullmatch(text.strip(" \t\r\n().;")))


def spec_lint(plan):
    """Check an already structurally valid probe plan before admitting work."""
    if not has_probes(plan):
        return []
    errors = []
    if "lean_spec" in plan:
        errors.append("Unknown lean_spec. Use the checked Lean planning formulas and lean_acceptance.")
    for claim in plan["intent"]["success_evidence"]:
        if _vacuous(claim["description"]):
            errors.append(f"{claim['id']}: incomplete or tautological success criterion")
    for node in plan["nodes"]:
        if node["selection"] != "primary":
            continue
        if {"lean_spec", "contract", "ensures"}.intersection(node):
            errors.append(f"{node['id']}: declare output guarantees in acceptance_criteria and required_evidence")
        for claim in node["acceptance_criteria"] + node["required_evidence"]:
            if _vacuous(claim["description"]):
                errors.append(f"{claim['id']}: incomplete or tautological claim")
        for ev in node["required_evidence"]:
            spec = ev["verification"]
            if "reuse" not in spec and (_vacuous(spec["procedure"]) or
                    (spec["method"] == "command" and _FORCED_SUCCESS.search(spec["procedure"]))):
                errors.append(f"{node['id']}/{ev['id']}: incomplete or vacuous verification procedure")
    if "lean_acceptance" in plan:
        errors.extend(atom_errors(plan, plan["lean_acceptance"]["goals"]))
    return errors


def work_spec_errors(result):
    """Reject edits to Plan in work submissions, but allow proposals under suggested_graph_changes."""
    if {"verified_against", "upstream_verdicts", "evidence_bundle"}.intersection(result):
        return ["Execute cannot submit Check evidence or runtime fingerprints."]
    reserved = {"plan", "intent", "criteria", "acceptance_criteria", "required_evidence", "verification",
                "lean_spec", "lean_acceptance", "lean_bindings", "formulas", "contract", "ensures",
                "upstream", "nodes", "edges", "agent", "deliverables", "source_requirements"}
    if reserved.intersection(result):
        return ["Execute cannot change the approved specification. Use suggested_graph_changes for Plan."]
    files = result.get("changed_files", [])
    if isinstance(files, list):
        for name in files:
            if not isinstance(name, str):
                return ["Execute changed_files must name files"]
            path = PurePosixPath(name.casefold().replace("\\", "/"))
            if path.parts[:1] == (".pyramid",) or (".pyramid" in path.parts and
                    (path.is_absolute() or ".." in path.parts)):
                return ["Execute cannot write Pyramid metadata. Submit plan changes to Plan."]
    return []


def atom_bindings(plan):
    """Collect links to an actual target of a probe covering the criterion."""
    bindings = {}
    for node in plan["nodes"]:
        if node["selection"] != "primary":
            continue
        for ev in node["required_evidence"]:
            verification = ev.get("verification", {})
            for atom, link in verification.get("lean_bindings", {}).items():
                bindings.setdefault(atom, []).append((node["id"], ev["id"], link["criterion"], link["target"]))
    return bindings


def atom_errors(plan, goals):
    """Tie each atom to a criterion that actually mentions it, including after Lean repair."""
    def names(text):
        return set(re.findall(r"[a-z][a-z0-9_]*", text)) if isinstance(text, str) else set()

    def linked_names(text):
        # Padding a real condition with a tautological clause such as
        # "x; y !y" cannot establish a criterion for y.
        clauses = (set(part.split()) for part in text.split(";"))
        return {literal.lstrip("!") for clause in clauses if not any("!" + t in clause for t in clause)
                for literal in clause}

    acceptance = plan.get("lean_acceptance", {})
    texts = {key.split("/")[-1]: text for key, text in goals.items()}
    texts.update(acceptance.get("gates", {}))
    claims = {key: linked_names(text) for key, text in texts.items() if isinstance(text, str)}
    used = {atom for text in texts.values() for atom in names(text)}
    producers = {key: names(text) for key, text in acceptance.get("evidence", {}).items()}
    bindings = atom_bindings(plan)
    errors = []
    for atom in sorted(used):
        if not any(atom in claims.get(criterion, ()) for _, _, criterion, _ in bindings.get(atom, [])):
            errors.append(f"Lean atom {atom} needs a criterion using it and a linked execution target")
    for owner, atoms in producers.items():
        for atom in sorted(atoms):
            if not any(f"{nid}/{ev}" == owner and atom in claims.get(criterion, ())
                       for nid, ev, criterion, _ in bindings.get(atom, [])):
                errors.append(f"{owner}: Lean atom {atom} needs a binding on this evidence producer")
    return errors


def binding_errors(spec):
    links = spec["lean_bindings"]
    if not isinstance(links, dict) or not 1 <= len(links) <= 10:
        return ["lean_bindings needs 1–10 atom links"]
    for atom, link in links.items():
        if (not isinstance(atom, str) or not re.fullmatch("[a-z][a-z0-9_]{0,39}", atom)
                or not isinstance(link, dict) or set(link) != {"criterion", "target"}
                or link["criterion"] not in spec.get("criteria", [])
                or link["target"] not in spec["probe"]["targets"]):
            return ["lean_bindings must map atoms to covered criteria and declared test targets"]
    return []


def assumption_errors(plan):
    from pyramid_rules import RULE_ID

    errors = []
    primary = {n["id"]: n for n in plan["nodes"] if n["selection"] == "primary"}
    for item in plan["intent"]["assumptions"]:
        if not isinstance(item.get("statement"), str) or not item["statement"].strip():
            errors.append(f"{item['id']}: statement must be non-empty")
        if set(item) - {"id", "statement", "confidence", "validation_node", "validity"}:
            errors.append("A plan cannot declare its own assumptions validated or accepted")
        if "validity" not in item:
            continue
        rule = item["validity"]
        fields = {"effect", "linked_nodes", "requirement", "review_by", "files", "acceptance_rule"}
        if (not isinstance(rule, dict) or not set(rule) <= fields
                or rule.get("effect") not in ("invalidating", "scoping")
                or not isinstance(rule.get("linked_nodes"), list) or not rule["linked_nodes"]
                or any(not isinstance(nid, str) or nid not in primary for nid in rule["linked_nodes"])
                or len(rule["linked_nodes"]) != len(set(rule["linked_nodes"]))
                or not isinstance(rule.get("files", {}), dict) or len(rule.get("files", {})) > 32
                or not all(_input(k) and isinstance(v, str) and SHA.fullmatch(v)
                           for k, v in rule.get("files", {}).items())
                or ("review_by" in rule and (not isinstance(rule["review_by"], str)
                    or not re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", rule["review_by"])))):
            errors.append(f"{item['id']}: invalid assumption validity contract")
        elif "acceptance_rule" in rule:
            if (rule["effect"] != "scoping" or "requirement" in rule or "validation_node" in item
                    or not isinstance(rule["acceptance_rule"], str) or not RULE_ID.fullmatch(rule["acceptance_rule"])):
                errors.append(f"{item['id']}: owner exceptions only qualify scoping assumptions without validation")
        elif rule["effect"] == "invalidating" or "requirement" in rule:
            node = primary.get(item.get("validation_node"), {})
            if not any(e["id"] == rule.get("requirement") and isinstance(e.get("verification"), dict)
                       and "probe" in e["verification"] for e in node.get("required_evidence", [])):
                errors.append(f"{item['id']}: link validation_node to one of its own probe requirements")
    return errors
