"""Bounded gate implications and candidate-bound Boolean observations."""
import json
import re

from pyramid_errors import PyramidError
from pyramid_graph import node_map, claim_relations
from pyramid_lean import Checker, contract_text, block_count
from pyramid_verification import contracts, _artifact, VerificationError

FORMAT = """Acceptance enabled. Add a third wrapper field "acceptance" beside candidate and formulas.
Use schema_version 3 for a hard coverage gate and 2 otherwise.
Leave lean_acceptance out of candidate (runtime fills it).
Keep gate criteria OUT of formulas. Return acceptance exactly as
{"inputs":["a"],"gates":{"AC-901":"!a b; a !b"},"evidence":{"GATE-901/EV-901":"!a b; a !b"}}.
List all independent input atoms in signature order. Use shared output atoms.
Map every primary audit AC ID to CNF. Map each primary producer NODE/EV (omit reuse)
to CNF guaranteed by its actual procedure, combining all tested rules. Require an
external channel with one lean-observation-v1 JSON per producer (owner NODE/EV,
inputs in order, rows mapping every binary input string to actual Boolean output fields).
Use exactly one lean-internal-v1 JSON on internal with owner, external_sha256,
exit_code 0, checked row count, mismatches 0, checks mapping check names to "passed".
Long CNFs including producer guarantees are automatically split into 12-clause
blocks and conjoined without extra evidence IDs. Keep each formula <=4096 chars. Every outcome needs a validating gate. Gate criteria
must entail the outcome. Never infer evidence guarantees from desired results."""


AUTO = """
In auto mode classify producer types faithfully. Set evidence type "boolean-table"
only for exhaustive Boolean command checks with exactly external and internal channels.
Keep manual, visual or non-enumerable work on ordinary harnesses. Supply gates and
producer formulas only for eligible outcome branches (all contributing tasks,
dependencies, validating gates and reused producers must qualify). Include intent
only if its entire chain qualifies. If none qualify return empty inputs, gates and
evidence inside acceptance. Planning formulas remain mandatory for all in-scope planning claims."""


def _closure(plan, nodes, start):
    seen, pending = {start}, [start]
    while pending:
        nid = pending.pop()
        for source, dest, kind in claim_relations(plan, nid):
            dep = source if kind == "contributes-to" else dest
            if kind not in {"alternative-to", "invalidates"} and dep in nodes and dep not in seen:
                seen.add(dep)
                pending.append(dep)
    return seen


def applicability(plan):
    """Classify before proof search. A failed proof never selects standard review."""
    nodes = {k: n for k, n in node_map(plan).items() if n["selection"] == "primary"}
    if plan.get("model_policy", {}).get("lean_acceptance") != "auto":
        return {"formal": sorted(nodes), "standard": {}}
    types = {k + "/" + e["id"]: e["type"] for k, n in nodes.items() for e in n["required_evidence"]}
    reasons = {}
    for nid in nodes:
        specs = contracts(plan, nid)
        if not specs:
            reasons[nid] = "No evidence contract"
        for spec in specs:
            owner = spec["owner"]
            if types.get(owner) != "boolean-table":
                reasons[nid] = f"{owner} has no exhaustive Boolean table contract"
            elif spec["method"] != "command" or set(spec["observations"]) != {"external", "internal"}:
                reasons[nid] = f"{owner} requires a non-tabular check"
    from pyramid_strategy import areas
    selected = areas(plan)
    approved = {k for k, a in selected.items() if a["mode"] == "both"}
    if selected:
        for nid, node in nodes.items():
            if not set(node["source_requirements"]) <= approved:
                reasons[nid] = "Outside the confirmed acceptance scope"
    formal = set()
    branches = {k for k, n in nodes.items() if n["kind"] == "outcome"}
    for nid in sorted(branches):
        if not any(e["from"] == nid and e["type"] == "validated-by" and
                   nodes.get(e["to"], {}).get("kind") == "audit" for e in plan["edges"]):
            reasons[nid] = "No primary validating gate"
    for nid in sorted(branches):
        branch = _closure(plan, nodes, nid)
        blocked = sorted(branch.intersection(reasons))
        if blocked:
            reasons.setdefault(nid, f"Standard review required by {blocked[0]}")
        else:
            formal.update(branch)
    for nid, node in nodes.items():
        if node["kind"] == "intent" and branches and branches <= formal:
            branch = _closure(plan, nodes, nid)
            if not branch.intersection(reasons):
                formal.update(branch)
    if selected:
        promised = {nid for nid in branches if set(nodes[nid]["source_requirements"]) <= approved}
        _require(promised and promised <= formal, "confirmed outcome lacks an eligible proof chain, review scope")
        if approved == selected.keys():
            _require(plan["intent"]["id"] in formal, "confirmed intent lacks an eligible proof chain")
    return {"formal": sorted(formal), "standard": {
        k: reasons.get(k, "Outside a fully enumerable outcome or intent chain")
        for k in sorted(nodes.keys() - formal)}}


def _internal(root, owner, run, external, count):
    reports = [o for o in run["observations"] if o["kind"] == "internal"]
    _require(len(reports) == 1 and len(reports[0]["artifacts"]) == 1, f"{owner} needs one internal report")
    try:
        _, data = _artifact(root, reports[0]["artifacts"][0])
        report = json.loads(data, object_pairs_hook=_unique)
    except (VerificationError, ValueError, OSError, RecursionError) as exc:
        raise PyramidError(f"Invalid internal report for {owner}: {exc}") from exc
    _require(isinstance(report, dict) and set(report) == {
        "schema", "owner", "external_sha256", "exit_code", "checked", "mismatches", "checks"}
        and report["schema"] == "lean-internal-v1" and report["owner"] == owner
        and report["external_sha256"] == external["sha256"], f"internal binding mismatch for {owner}")
    checks = report["checks"]
    _require(all(type(report[k]) is int and report[k] == v for k, v in
                 (("exit_code", 0), ("checked", count), ("mismatches", 0)))
             and isinstance(checks, dict) and checks and all(
                 re.fullmatch("[A-Za-z][A-Za-z0-9_-]{0,63}", k) and v == "passed"
                 for k, v in checks.items()), f"failed or inconsistent internal checks for {owner}")


def _require(condition, message):
    if not condition:
        raise PyramidError("Lean acceptance: " + message)


def _claims(texts, formulas):
    _require(isinstance(formulas, dict) and formulas.keys() == texts.keys(), f"expected claims {sorted(texts)}")
    result = {}
    for key, text in texts.items():
        value = formulas[key]
        _require(isinstance(value, str) and 0 < len(value) <= 4096, f"invalid CNF for {key}")
        result[key] = [text, [part.split() for part in value.split(";")]]
    return result


def _unique(pairs):
    data = dict(pairs)
    _require(len(data) == len(pairs), "duplicate observation field")
    return data


def _observe(checker, root, owner, run, inputs):
    external = [o for o in run["observations"] if o["kind"] == "external"]
    _require(len(external) == 1 and len(external[0]["artifacts"]) == 1, f"{owner} needs one external table")
    try:
        _, data = _artifact(root, external[0]["artifacts"][0])
        table = json.loads(data, object_pairs_hook=_unique)
    except (VerificationError, ValueError, OSError, RecursionError) as exc:
        raise PyramidError(f"Invalid observation for {owner}: {exc}") from exc
    _require(isinstance(table, dict) and set(table) == {"schema", "owner", "inputs", "rows"}
             and table["schema"] == "lean-observation-v1" and table["owner"] == owner
             and table["inputs"] == inputs, f"table binding mismatch for {owner}")
    rows = table["rows"]
    outputs = set(checker.names) - set(inputs)
    _require(isinstance(rows, dict) and len(rows) == 2 ** len(inputs), f"incomplete inputs for {owner}")
    for bits, values in rows.items():
        _require(len(bits) == len(inputs) and set(bits) <= {"0", "1"} and isinstance(values, dict)
                 and values and values.keys() <= outputs and all(type(v) is bool for v in values.values()),
                 f"invalid row {owner} {bits[:20]}")

    _internal(root, owner, run, external[0]["artifacts"][0], len(rows))
    # Missing output fields are unconstrained. A proof must hold for either value.
    variables = dict(zip(checker.names, checker.variables))

    def tree(prefix):
        if len(prefix) == len(inputs):
            return "(" + " && ".join(("" if v else "!") + variables[k]
                                    for k, v in sorted(rows[prefix].items())) + ")"
        var = variables[inputs[len(prefix)]]
        return f"(if {var} then {tree(prefix + '1')} else {tree(prefix + '0')})"

    key = run["id"]
    ref = f"o{len(checker.refs)}"
    checker.lines.append(f"def {ref} ({checker.args} : Bool) : Bool := {tree('')}")
    checker.refs[key] = ref
    models = set()
    for row in checker.rows:
        values = dict(zip(checker.names, row))
        bits = "".join(str(int(values[k])) for k in inputs)
        if all(values[k] == v for k, v in rows[bits].items()):
            models.add(row)
    checker.models[key] = models
    checker.check(f"sufficiency {key} {owner}", [key], [owner])
    return key


def verify(plan, root=None, state=None, target=None, payload=None, *, budget=None):
    contract = plan["lean_acceptance"]
    _require(isinstance(contract, dict) and set(contract) == {"inputs", "goals", "gates", "evidence"}, "invalid fields")
    eligible = applicability(plan)["formal"]
    if not eligible:
        _require(contract["inputs"] == [] and contract["gates"] == {} and contract["evidence"] == {},
                 "unexpected contracts outside formal scope")
        return []
    nodes = {k: n for k, n in node_map(plan).items() if k in eligible}
    if target is not None and target not in nodes:
        return []
    specs = {k: contracts(plan, k) for k in nodes}
    claims = {k: [k + "/" + ac["id"] for ac in n["acceptance_criteria"]] for k, n in nodes.items()}
    gates = {k + "/" + ac["id"]: ac["description"] for k, n in nodes.items() if n["kind"] == "audit"
             for ac in n["acceptance_criteria"]}
    raw = contract["gates"]
    ids = {k.split("/")[1] for k in gates}
    _require(isinstance(raw, dict) and len(ids) == len(gates) and raw.keys() == ids, "gate AC coverage")
    procedures = {}
    for entries in specs.values():
        for spec in entries:
            _require({"external", "internal"} <= set(spec["observations"]),
                     f'{spec["owner"]} needs external and internal observations')
            procedures[spec["owner"]] = spec["procedure"]
    groups = contract_text(plan)
    goals = contract["goals"]
    _require(isinstance(goals, dict) and goals.keys() == {k for g in groups.values() for k in g}, "goal coverage")
    if not any(n["kind"] == "intent" for n in nodes.values()):
        groups = {name: {k: v for k, v in g.items() if k.split("/")[0] in nodes}
                  for name, g in groups.items() if name not in ("intent", "requirements")}
    compiled = {**{name: _claims(g, {k: goals[k] for k in g}) for name, g in groups.items() if g},
                       "gates": _claims(gates, {k: raw[k.split("/")[1]] for k in gates}),
                       "evidence": _claims(procedures, contract["evidence"])}
    checker = Checker(compiled)
    if budget is not None:
        budget.update({key: block_count(clauses) for g in compiled.values()
                       for key, (_, clauses) in g.items()})
    inputs = contract["inputs"]
    _require(isinstance(inputs, list) and inputs and all(isinstance(x, str) for x in inputs)
             and len(set(inputs)) == len(inputs) and set(inputs) < set(checker.names), "invalid input partition")
    scope = set(nodes) if target is None else _closure(plan, nodes, target)
    facts = {}
    for nid in sorted(scope):
        if target is None:
            facts.update({s["owner"]: s["owner"] for s in specs[nid]})
            continue
        item = state["nodes"][nid]
        _require(nid == target or item["verification"] == "passed", f"unverified dependency {nid}")
        audit = payload if nid == target else item.get("last_audit")
        runs = {p["requirement"]: p["run"] for p in (audit or {}).get("proofs", [])}
        for spec in specs[nid]:
            run = runs.get(spec["requirement"])
            owner = spec["owner"]
            _require(run and run["id"] == facts.get(owner, run["id"]), f"missing or divergent RUN for {owner}")
            if owner not in facts:
                facts[owner] = _observe(checker, root, owner, run, inputs)

    premises = sorted(facts.values())
    checker.check("consistency acceptance", premises)
    # A single satisfying assignment cannot establish totality on the input domain.
    variables = dict(zip(checker.names, checker.variables))
    domain = " ".join(variables[k] for k in inputs)
    outputs = " ".join(v for k, v in variables.items() if k not in inputs)
    joint = " && ".join(f"({checker.refs[k]} {checker.args})" for k in premises)
    common = set(checker.rows).intersection(*(checker.models[k] for k in premises))
    columns = [checker.names.index(k) for k in inputs]
    if len({tuple(row[i] for i in columns) for row in common}) != 2 ** len(inputs):
        checker.errors.append("conflicting evidence or restricted input domain")
    else:
        checker.lines.append(f"example : ∀ {domain} : Bool, ∃ {outputs} : Bool, ({joint}) = true := by decide")
        checker.results.append({"check": "coverage input domain", "passed": True})
    for nid in sorted(scope):
        for key in claims[nid]:
            linked = sorted({facts[s["owner"]] for s in specs[nid] if key.split("/")[1] in s["criteria"]})
            _require(linked, f"uncovered {key}")
            checker.check(f"coverage evidence {key}", linked, [key])
        validators = [e["to"] for e in plan["edges"] if e["from"] == nid and e["type"] == "validated-by"
                      and e["to"] in scope and nodes[e["to"]]["kind"] == "audit"]
        if validators or nodes[nid]["kind"] == "outcome":
            _require(validators, f"missing gate for {nid}")
            checker.check(f"sufficiency gates {nid}", [k for v in validators for k in claims[v]], claims[nid])
        if nodes[nid]["kind"] == "intent":
            children = [e["from"] for e in plan["edges"] if e["to"] == nid and e["type"] == "contributes-to"
                        and e["from"] in scope and nodes[e["from"]]["kind"] == "outcome"]
            checker.check(f"sufficiency outcomes {nid}", [k for c in children for k in claims[c]], claims[nid])
            checker.check("sufficiency intent requirements", claims[nid], list(groups["requirements"]))
    return checker.finish("acceptance")
