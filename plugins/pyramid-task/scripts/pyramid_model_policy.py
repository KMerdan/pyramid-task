"""Pure, intent-scoped model selection and role resolution."""
from pyramid_errors import PyramidError

ROLES = ("plan", "execute", "check", "advise")
HOSTS = ("codex", "claude")
NODE_ROLE = {
    "intent": "plan", "outcome": "plan", "capability": "plan",
    "work-package": "plan", "decision": "plan", "contract": "plan",
    "implementation": "execute", "integration": "execute", "risk-control": "execute",
    "audit": "check", "research": "advise",
}
OPERATIONS = ("plan", "replan", "expand", "work", "audit", "advise", "review")


def policy_errors(policy):
    if not isinstance(policy, dict) or set(policy) - {"host", "roles", "resolved", "lean", "lean_acceptance", "strategy"}:
        return ["model_policy must contain host and roles"]
    if "lean_acceptance" in policy:
        mode = policy["lean_acceptance"]
        if (mode is not True and mode != "auto") or policy.get("lean") is not True:
            return ["lean_acceptance must be true or auto and requires Lean planning"]
    if "lean" in policy and policy["lean"] is not True:
        return ["model_policy.lean must be true when present"]
    if policy.get("host") not in HOSTS:
        return ["model_policy.host must be codex or claude"]
    fields = ("roles", "resolved") if policy["host"] == "claude" else ("roles",)
    if "resolved" in policy and policy["host"] != "claude":
        return ["Only Claude picker aliases need resolved model IDs"]
    for field in fields:
        roles = policy.get(field)
        if not isinstance(roles, dict) or set(roles) != set(ROLES):
            return [f"model_policy.{field} must specify Plan, Execute, Check and Advise"]
        if any(not isinstance(v, str) or not v.strip() or v.strip() != v for v in roles.values()):
            return ["Every selected model must be a nonempty host catalog value"]
    if "strategy" in policy:
        from pyramid_strategy import strategy_errors
        return strategy_errors(policy)
    return []


def route(policy, operation, node=None):
    errors = policy_errors(policy)
    if errors:
        raise PyramidError(errors[0])
    if operation == "work":
        if not node or node.get("kind") not in NODE_ROLE:
            raise PyramidError("Work requires a known node kind")
        role = NODE_ROLE[node["kind"]]
    elif operation in ("audit", "review"):
        role = "check"
    elif operation in ("plan", "replan", "expand"):
        role = "plan"
    elif operation == "advise":
        role = "advise"
    else:
        raise PyramidError(f"Unknown model operation: {operation}")
    selection = {"host": policy["host"], "role": role, "model": policy["roles"][role]}
    if policy["host"] == "claude":
        selection["resolved"] = policy["resolved"][role]
    return selection


def model_menu(host, models):
    if not models:
        raise PyramidError(f"{host} returned an empty model catalog")
    families = (("astra", "sol", "astra", "sol") if host == "codex"
                else ("fable", "opus", "fable", "sonnet"))
    default = next((m for m in models if m.get("default")), models[0])
    suggestions = {}
    for role, family in zip(ROLES, families):
        preferred = next((m for m in models if family in m["label"].lower()), default)
        suggestions[role] = preferred["value"]
    return {"host": host, "models": models, "suggestions": suggestions}
