"""Bounded Boolean contracts. Only generated identifiers and fixed syntax reach Lean."""
from itertools import product
import json
from pathlib import Path
import re
import subprocess
import tempfile

from pyramid_errors import PyramidError
from pyramid_lean_setup import executable


def contract_text(plan):
    groups = {"requirements": {r["id"]: r["description"] for r in plan["intent"]["success_evidence"]},
              "intent": {}, "outcomes": {}, "tasks": {}}
    for node in plan["nodes"]:
        if node["selection"] != "primary" or node["kind"] == "audit":
            continue
        group = {"intent": "intent", "outcome": "outcomes"}.get(node["kind"], "tasks")
        for ac in node["acceptance_criteria"]:
            groups[group][node["id"] + "/" + ac["id"]] = ac["description"]
    from pyramid_strategy import areas
    selection = areas(plan)
    if selection:
        chosen = {k for k, v in selection.items() if v["mode"] != "off"}
        nodes = {n["id"] for n in plan["nodes"] if set(n["source_requirements"]) <= chosen}
        groups["requirements"] = {k: v for k, v in groups["requirements"].items() if k in chosen}
        groups["intent"] = {k: v for k, v in groups["intent"].items() if k.split("/")[1] in
                            {"AC-I-" + req for req in chosen}}
        for name in ("outcomes", "tasks"):
            groups[name] = {k: v for k, v in groups[name].items() if k.split("/")[0] in nodes}
    return groups


def run_lean(lines):
    with tempfile.TemporaryDirectory() as folder:
        Path(folder, "Checks.lean").write_text("\n".join(lines) + "\n#check Nat\n", encoding="utf-8")
        try:
            result = subprocess.run([executable(), "Checks.lean"], cwd=folder, timeout=30,
                                    stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                    stderr=subprocess.STDOUT, text=True)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise PyramidError(f"Lean unknown: {exc}") from exc
        if result.returncode or result.stdout.strip() != "Nat : Type":
            raise PyramidError("Lean unknown: check the Lean 4 toolchain or simplify contracts. " + result.stdout[:600])


CLAUSES_PER_BLOCK = 12
MAX_BLOCKS = 64


def block_count(clauses):
    return (len(clauses) + CLAUSES_PER_BLOCK - 1) // CLAUSES_PER_BLOCK


def _validate(groups):
    atoms = set()
    seen = set()
    blocks = 0
    for name, group in groups.items():
        if not isinstance(group, dict) or not group:
            raise PyramidError(f"Lean coverage: missing {name} claims")
        for key, value in group.items():
            pattern = r"[A-Z][A-Z0-9-]*" + ("" if name == "requirements" else r"/[A-Z][A-Z0-9-]*")
            if not re.fullmatch(pattern, key) or key in seen or len(seen) >= 64:
                raise PyramidError(f"Lean unknown: expected unique claim IDs (64 maximum), got {key}")
            seen.add(key)
            if not (isinstance(value, list) and len(value) == 2 and isinstance(value[0], str)
                    and value[0].strip() and isinstance(value[1], list) and value[1]):
                raise PyramidError(f"Lean unknown: {key} needs [description, CNF] with nonempty clauses")
            blocks += block_count(value[1])
            if blocks > MAX_BLOCKS:
                raise PyramidError(f"Lean unknown: {key} exceeds the {MAX_BLOCKS}-block budget ({blocks} needed so far)")
            for clause in value[1]:
                if not (isinstance(clause, list) and 1 <= len(clause) <= 8 and
                        all(isinstance(x, str) and re.fullmatch(r"!?[a-z][a-z0-9_]{0,39}", x) for x in clause)):
                    raise PyramidError(f"Lean unknown: invalid Boolean clause in {key}")
                atoms.update(x.lstrip("!") for x in clause)
    if len(atoms) > 10:
        raise PyramidError("Lean unknown: MVP supports up to ten distinct Boolean atoms")
    return sorted(atoms)


def _by_node(group):
    nodes = {}
    for key in group:
        nodes.setdefault(key.split("/")[0], []).append(key)
    return nodes


class Checker:
    """Enumerate witnesses in Python and have Lean check each result independently."""

    def __init__(self, groups):
        self.names = _validate(groups)
        self.rows = list(product((False, True), repeat=len(self.names)))
        self.variables = [f"x{i}" for i in range(len(self.names))]
        self.args = " ".join(self.variables)
        self.lines = ["set_option linter.unusedVariables false", "set_option maxHeartbeats 2000000"]
        self.refs = {}
        self.models = {}
        self.results = []
        self.errors = []
        self.certified = set()
        for group in groups.values():
            for key, (_, clauses) in group.items():
                cnf = [[(self.names.index(x.lstrip("!")), x.startswith("!")) for x in c] for c in clauses]
                terms = ["(" + " || ".join(("!" if neg else "") + self.variables[i]
                         for i, neg in clause) + ")" for clause in cnf]
                ref = f"c{len(self.refs)}"
                if len(terms) > CLAUSES_PER_BLOCK:
                    parts = []
                    for offset in range(0, len(terms), CLAUSES_PER_BLOCK):
                        part = f"{ref}p{len(parts)}"
                        expr = " && ".join(terms[offset:offset + CLAUSES_PER_BLOCK])
                        self.lines.append(f"def {part} ({self.args} : Bool) : Bool := {expr}")
                        parts.append(f"({part} {self.args})")
                    terms = parts
                expr = " && ".join(terms)
                self.refs[key] = ref
                self.lines.append(f"def {ref} ({self.args} : Bool) : Bool := {expr}")
                self.models[key] = {row for row in self.rows if all(
                    any(row[i] != neg for i, neg in clause) for clause in cnf)}
                if len(self.models[key]) == len(self.rows):
                    self.errors.append(f"vacuous claim {key}")

    def check(self, label, premises, goals=()):
        # A witness satisfies all premises and falsifies at least one goal.
        def common(keys):
            return set(self.rows).intersection(*(self.models[k] for k in keys))

        def conjunction(keys, args):
            return " && ".join(f"({self.refs[k]} {args})" for k in keys) or "true"

        witnesses = common(premises)
        # No implication is evidence when its premises cannot all hold.
        if goals and not witnesses:
            self.errors.append(f"unsatisfiable premises for {label}")
            self.results.append({"check": label, "passed": False})
            return
        if goals:
            # Check a concrete satisfying input independently of the proof
            # that no counterexample exists.
            key = frozenset(premises)
            if key and key not in self.certified:
                sample = " ".join(str(v).lower() for v in min(witnesses))
                self.lines.append(f"example : ({conjunction(premises, sample)}) = true := by decide")
                self.certified.add(key)
            witnesses -= common(goals)
        row = min(witnesses) if witnesses else None
        args = self.args if row is None else " ".join(str(v).lower() for v in row)

        expr = conjunction(premises, args)
        if goals:
            expr += f" && !({conjunction(goals, args)})"
        binder = f"∀ {args} : Bool, " if row is None else ""
        self.lines.append(f"example : {binder}({expr}) = {str(row is not None).lower()} := by decide")
        kind = label.split()[0]
        passed = bool(witnesses) if kind in ("consistency", "necessity") else not witnesses
        result = {"check": label, "passed": passed}
        if row is not None:
            result["witness"] = dict(zip(self.names, row))
        self.results.append(result)
        if not passed and kind != "necessity":
            self.errors.append(json.dumps(result))

    def decomposition(self, parent, children, goals):
        keys = [k for group in children.values() for k in group]
        self.check("sufficiency " + parent, keys, goals)
        for goal in goals:
            self.check(f"coverage {parent} {goal}", keys, [goal])
        for child, items in children.items():
            self.check(f"necessity {parent} {child}", [k for k in keys if k not in items], goals)

    def finish(self, stage):
        run_lean(self.lines)
        if self.errors:
            raise PyramidError(f"Lean {stage} failed: " + "; ".join(self.errors))
        return self.results


def verify(groups, plan=None):
    checker = Checker(groups)
    checker.check("consistency " + list(groups)[-1], [k for g in groups.values() for k in g])
    if plan is None:
        if "outcomes" in groups:
            checker.decomposition("outcomes→intent", _by_node(groups["outcomes"]), list(groups["intent"]))
        else:
            checker.decomposition("intent→requirements", {k: [k] for k in groups["intent"]},
                                  list(groups["requirements"]))
    else:
        nodes = _by_node({**groups["intent"], **groups["outcomes"], **groups["tasks"]})
        children = {}
        for edge in plan["edges"]:
            src, dst = edge["from"], edge["to"]
            if edge["type"] == "contributes-to" and src in nodes and dst in nodes:
                children.setdefault(dst, {})[src] = nodes[src]
        for parent in _by_node(groups["outcomes"]):
            if parent not in children:
                raise PyramidError(f"Lean coverage: no contributing work for {parent}")
        for parent, items in children.items():
            checker.decomposition(parent, items, nodes[parent])
        leaves = {n: keys for n, keys in nodes.items() if n not in children}
        checker.decomposition("leaves→requirements", leaves, list(groups["requirements"]))
    return checker.finish(list(groups)[-1])


FORMAT = """Return {"candidate": <requested plan or expansion>, "formulas": {"REQ-001":"!a b; !b a","AC-101":"!a b", ...}}.
Use a flat map keyed by success_evidence ID and acceptance criterion ID (no node prefix).
Cover all in-scope primary non-audit criteria including retained nodes. Without a strategy all are in scope.
Each value is CNF: semicolon separates AND clauses, spaces separate OR literals, ! negates.
Use at most ten shared lowercase Boolean atoms (ASCII letters, digits, underscores),
64 blocks total, 8 literals per clause. Runtime splits long CNFs into 12-clause blocks per claim. Encode actual rules in both
directions when required. Keep delivery-only constraints explicit in evidence.
Do not assume goals, weaken requirements or invent guarantees. Return {"unknown":"reason"}
if unsupported. Never return Lean source."""


def repair_references(candidate, errors, repair):
    """Patch only invalid evidence links in an unpublished draft."""
    if not errors or not all(": supports unknown node " in error for error in errors):
        return None
    invalid = {error.split(":")[0] for error in errors}
    entries = {e["id"]: e for e in candidate["evidence"] if e["id"] in invalid}
    nodes = {n["id"]: [n["title"], n["source_requirements"]] for n in candidate["nodes"]}
    prompt = ("Return JSON mapping only the listed evidence IDs to corrected, nonempty supports arrays "
              "of node IDs. Preserve valid references. Do not use tools or invent links. "
              "Return {} if insufficient evidence.\n" + json.dumps({"evidence": entries, "nodes": nodes}))
    patch, observation = repair(prompt)
    if patch.keys() != entries.keys():
        raise PyramidError("Expected only the invalid evidence IDs")
    for key, links in patch.items():
        if (not isinstance(links, list) or not links or any(not isinstance(x, str) or x not in nodes for x in links)
                or not (set(entries[key]["supports"]) & nodes.keys()) <= set(links)):
            raise PyramidError(f"Invalid replacement links for {key}")
    for key, links in patch.items():
        entries[key]["supports"] = links
    return {"stage": "evidence", "ids": sorted(patch), "diagnostic": "; ".join(errors)[:1600],
            "observation": observation}


def check_plan(candidate, formulas, repair, previous=None):
    """Freeze source text. Retry only the first broken layer, once, before publication."""
    sources = contract_text(candidate)
    ids = [key.split("/")[-1] for group in sources.values() for key in group]
    if len(ids) != len(set(ids)):
        raise PyramidError("Lean coverage: requirement and criterion IDs must be distinct")
    if not isinstance(formulas, dict) or formulas.keys() - set(ids):
        raise PyramidError("Lean coverage: expected formulas keyed only by requirement and non-audit AC IDs")
    groups = {}
    report = {"contracts": groups, "checks": []}
    if previous:
        report["repair"] = previous
    layers = (("intent", ("requirements", "intent")), ("outcomes", ("outcomes",)), ("tasks", ("tasks",)))
    visible = {}
    for stage, names in layers:
        visible.update({k.split("/")[-1]: text for name in names for k, text in sources[name].items()})
        editable = {k.split("/")[-1] for k in sources[stage]}
        # Never rewrite an existing success requirement during proof search.
        editable.update(visible.keys() - formulas.keys())
        while True:
            try:
                for name in names:
                    groups[name] = {}
                    for key, text in sources[name].items():
                        cid = key.split("/")[-1]
                        raw = formulas.get(cid)
                        if not isinstance(raw, str) or len(raw) > 4096:
                            raise PyramidError(f"Missing or invalid formula for {cid}")
                        groups[name][key] = [text, [c.split() for c in raw.split(";")]]
                report["checks"].extend(verify(groups, candidate if stage == "tasks" else None))
                break
            except PyramidError as exc:
                if "repair" in report or str(exc).startswith("Lean unknown:"):
                    raise
                allowed = sorted(editable)
                diagnostic = str(exc)[:1600]
                prompt = ("Repair only erroneous formulas in the failed layer. Return a nonempty JSON map "
                          "of changed ID to CNF string only. Preserve all claim meanings. If the actual plan "
                          "is insufficient return an empty object for replanning. No tools.\n" + FORMAT.split("\n", 1)[1]
                          + "\n" + json.dumps({"editable": allowed, "failure": diagnostic,
                                              "claims": visible,
                                              "formulas": {k: formulas.get(k) for k in visible}},
                                             ensure_ascii=False))
                changes, observation = repair(prompt)
                if not changes or changes.keys() - set(allowed) or any(
                        not isinstance(v, str) or v == formulas.get(k) for k, v in changes.items()):
                    raise PyramidError(f"Lean {stage} needs replan or valid local edits: {diagnostic}") from exc
                report["repair"] = {"stage": stage, "ids": sorted(changes), "diagnostic": diagnostic,
                                    "observation": observation}
                formulas = {**formulas, **changes}
    from pyramid_probe_spec import atom_errors, has_probes
    if has_probes(candidate):
        goals = {key: "; ".join(" ".join(c) for c in clauses)
                 for group in groups.values() for key, (_, clauses) in group.items()}
        issues = atom_errors(candidate, goals)
        if issues:
            raise PyramidError("; ".join(issues))
    return report
