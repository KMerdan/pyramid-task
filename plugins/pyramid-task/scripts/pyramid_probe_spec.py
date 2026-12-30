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


def placeholder(text):
    return (not isinstance(text, str) or not text.strip()
            or re.search(r"\b(TODO|TBD|FIXME)\b|\|\|\s*(true\b|:|exit\s+0\b)", text, re.I) is not None
            or text.strip().casefold().rstrip(".;") in {"", "true", "1=1", "1 == 1", "pass", "exit 0"})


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
