"""Pure identity contract over supplied observations: no files, clock or processes.

An observation describes one read of one root. A decision compares a saved
observation with current ones and is reference-only: it never moves a claim,
grants a waiver, rebinds a resource or selects a policy.
"""
from __future__ import annotations

import copy
import re

from pyramid_errors import PyramidError
from pyramid_state import canonical_sha256

OBSERVATION = "pyramid-identity-observation-v1"
DECISION = "pyramid-identity-decision-v1"
AUTHORITY = "reference_only"
LEVELS = ("repository", "checkout", "project", "intent")
RELATIONS = ("continuous", "uncertain", "separate")  # weakest last
CHOICES = {
    "role": ("live", "snapshot"),
    "status": ("verified", "no-project", "unverified", "absent", "unreachable"),
    "kind": ("main", "linked", "separate", "directory"),
    "file": ("lock", "ledger"),
}
# Reasons why a read found no trusted project. The rest only qualify a read.
PROBLEMS = ("root-missing", "unreadable", "project-missing", "metadata-redirected",
            "project-invalid", "storage-pending", "changed-while-reading")
NOTES = ("snapshot", "history-missing", "git-unreadable", "worktree-unregistered")
NATIVE = re.compile(r"[0-9]+:[0-9]+")
NUMBER = re.compile(r"-?[0-9]+")
HASH = re.compile(r"[0-9a-f]{64}")
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,199}")


def require(condition, message="Invalid identity observation"):
    if not condition:
        raise PyramidError(message)


def text(value, pattern=None):
    require(isinstance(value, str) and value and "\0" not in value
            and (pattern is None or pattern.fullmatch(value)))
    return value


def count(value):
    require(type(value) is int and value >= 0)
    return value


def choice(name, value):
    require(value in CHOICES[name])
    return value


def named(level, basis, **facts):
    return {"id": canonical_sha256([level, *basis]), **facts}


def published(revision):
    """Project-owned facts from the committed head. They never depend on location."""
    event, ledger = revision["event"], revision["ledger"]
    return dict(
        context_id=text(revision["context_id"]),
        plan_revision=count(revision["plan_revision"]),
        graph_version=count(revision["graph_version"]),
        lifecycle=text(revision["lifecycle"]),
        event=event and dict(id=text(event["id"], NAME), sha256=text(event["sha256"], HASH),
                             type=text(event["type"]), at=text(event["at"])),
        head_sha256=revision["head_sha256"] and text(revision["head_sha256"], HASH),
        ledger=ledger and dict(origin=text(ledger["origin"], HASH),
                               chain_sha256=text(ledger["chain_sha256"], HASH),
                               entries=count(ledger["entries"])))


def seal(facts):
    """Rebuild an observation from its facts, then derive its labels, guard and digest.

    Rebuilding keeps the format closed. A saved copy with unknown, missing or
    edited fields no longer equals its own rebuilt form. The guard says whether
    a project is still the one observed. The digest only covers this record.
    """
    parts, revision = facts["identities"], facts["revision"]
    repository, checkout, project, intent = (parts[level] for level in LEVELS)
    root = facts["root"] and text(facts["root"], NATIVE)
    verified = choice("status", facts["status"]) == "verified"
    require(all((item is not None) == verified for item in (project, intent, revision)))
    require(root is not None or facts["status"] in ("absent", "unreachable"))
    require(all(reason in PROBLEMS + NOTES for reason in facts["reasons"]))
    require(checkout is not None or repository is None)
    if repository is not None:
        native = text(repository["native"], NATIVE)
        repository = named("repository", [native], native=native)
    if checkout is not None:
        native, admin = text(checkout["native"], NATIVE), checkout["admin"]
        require((admin is None) == (repository is None) == (checkout["kind"] == "directory"))
        require(type(checkout["registered"]) is bool)
        checkout = named("checkout", [native, admin and text(admin, NATIVE)],
                         kind=choice("kind", checkout["kind"]), native=native, admin=admin,
                         registered=checkout["registered"])
    tasks, guard = [], None
    if verified:
        revision = published(revision)
        metadata = text(project["metadata"], NATIVE)
        anchors = [dict(file=choice("file", item["file"]), native=text(item["native"], NATIVE),
                        changed_ns=text(item["changed_ns"], NUMBER)) for item in project["anchors"]]
        origin = revision["ledger"] and revision["ledger"]["origin"]
        project = named("project", [root, metadata, origin], metadata=metadata, anchors=anchors)
        genesis = intent["genesis"] and dict(id=text(intent["genesis"]["id"], NAME),
                                             sha256=text(intent["genesis"]["sha256"], HASH))
        plan_id = text(intent["plan_id"])
        intent = named("intent", [project["id"], plan_id, genesis], plan_id=plan_id, genesis=genesis)
        tasks = [named("task", [intent["id"], text(item["node_id"])], node_id=item["node_id"],
                       claim=text(item["claim"], HASH)) for item in parts["tasks"]]
        if facts["role"] == "live":
            # Taking the project lock may create the lock file, so it cannot
            # invalidate a guard that its own holder is about to confirm.
            kept = [item for item in anchors if item["file"] != "lock"]
            guard = canonical_sha256(["guard", facts["path"], repository, checkout,
                                      project["id"], kept, revision])
    value = dict(schema=OBSERVATION, authority=AUTHORITY, observed_at=text(facts["observed_at"]),
                 path=text(facts["path"]), root=root, role=choice("role", facts["role"]),
                 status=facts["status"], reasons=list(facts["reasons"]),
                 identities=dict(repository=repository, checkout=checkout, project=project,
                                 intent=intent, tasks=tasks),
                 revision=revision, guard=guard)
    return dict(value, digest=canonical_sha256(value))


def check(value):
    """Accept only an intact observation. Damage must never read as a match."""
    try:
        intact = seal(value) == value
    except (AttributeError, KeyError, TypeError, ValueError) as error:
        raise PyramidError("Invalid identity observation") from error
    require(intact, "Damaged or edited identity observation")
    return value


def check_prior(value):
    check(value)
    require(value["status"] == "verified" and value["role"] == "live",
            "A prior must be a verified live project observation")
    return value


def level(relation, *reasons):
    return dict(relation=relation, reasons=list(reasons))


def device(native):
    return native.split(":")[0]


def carried(prior, current):
    """Accept one renumbered device only for an otherwise identical tree in place."""
    old, new = prior["root"], current["root"]
    if (current["identities"]["project"] is None or prior["path"] != current["path"]
            or device(old) == device(new)):
        return prior, False

    def shift(native):
        return f"{device(new)}:{native.split(':')[1]}" if device(native) == device(old) else native

    moved = copy.deepcopy(prior)
    moved["root"] = shift(old)
    parts = moved["identities"]
    for item in (parts["repository"], parts["checkout"], *parts["project"]["anchors"]):
        if item:
            item["native"] = shift(item["native"])
    if parts["checkout"] and parts["checkout"]["admin"]:
        parts["checkout"]["admin"] = shift(parts["checkout"]["admin"])
    parts["project"]["metadata"] = shift(parts["project"]["metadata"])
    return (prior, False) if files_changed(moved, current) else (moved, True)


def files_changed(prior, current):
    """An equal inode is necessary, not sufficient: Linux can reuse it at once."""
    old, new = prior["identities"]["project"], current["identities"]["project"]
    changed = []
    if prior["root"] != current["root"]:
        changed.append("root-changed")
    if old["metadata"] != new["metadata"]:
        changed.append("metadata-changed")
    if not changed and all(item not in new["anchors"] for item in old["anchors"]):
        comparable = {item["file"] for item in old["anchors"]} & {item["file"] for item in new["anchors"]}
        changed.append("anchor-changed" if comparable else "anchor-missing")
    return changed


def history(prior, current, evidence, same_files):
    """Compare committed history. Equal plan or context labels are never consulted alone."""
    old, new = prior["revision"], current["revision"]
    began, begins = prior["identities"]["intent"], current["identities"]["intent"]
    event, ledger = old["event"], old["ledger"]
    retained = event is not None and any(
        (item["id"], item["sha256"]) == (event["id"], event["sha256"]) for item in evidence["events"])
    same_intent = began["genesis"] is not None and all(
        began[key] == begins[key] for key in ("plan_id", "genesis"))
    if ledger and new["ledger"]:
        if ledger["origin"] != new["ledger"]["origin"]:
            return level("separate", "history-unrelated")
    elif not retained and not same_intent:
        return (level("uncertain", "history-unconfirmed") if same_files
                else level("separate", "history-unrelated"))
    if ledger and ledger["chain_sha256"] not in evidence["chains"]:
        return (level("separate", "history-forked") if len(evidence["chains"]) >= ledger["entries"]
                else level("uncertain", "history-behind"))
    if retained:
        return level("continuous")
    if any((item["plan_id"], item["graph_version"]) == (began["plan_id"], old["graph_version"])
           for item in evidence["events"]):
        return level("separate", "history-forked")
    return level("uncertain", "history-behind" if same_intent else "history-unconfirmed")


def project_level(prior, current, evidence):
    if current["role"] == "snapshot":
        return level("separate", "snapshot")
    if current["status"] == "no-project":
        # An unmounted volume can leave an empty folder at the same path.
        offline = prior["path"] == current["path"] and device(prior["root"]) != device(current["root"])
        return level("uncertain", "device-changed") if offline else level("separate", "project-missing")
    if current["status"] != "verified":
        return level("uncertain", *(item for item in current["reasons"] if item in PROBLEMS))
    changed = files_changed(prior, current)
    result = history(prior, current, evidence, not changed)
    if result["relation"] != "separate" and changed:
        return level("uncertain", *result["reasons"], *changed)
    return result


def git_levels(prior, current):
    before, after = prior["identities"]["checkout"], current["identities"]["checkout"]
    plain = before is not None and before["kind"] == "directory"
    if before is None or after is None:
        why = ["git-unreadable"] if before is None or current["root"] else [
            item for item in current["reasons"] if item in PROBLEMS]
        return None if plain else level("uncertain", *why), level("uncertain", *why)
    if plain:
        if after["kind"] != "directory":
            return None, None
        same = before["native"] == after["native"]
        return None, level("continuous") if same else level("uncertain", "checkout-changed")
    if after["kind"] == "directory":
        return level("uncertain", "repository-missing"), level("uncertain", "repository-missing")
    same = (prior["identities"]["repository"]["native"] == current["identities"]["repository"]["native"])
    repository = level("continuous") if same else level("uncertain", "repository-changed")
    reasons = []
    if any(before[key] != after[key] for key in ("native", "admin")):
        reasons.append("checkout-changed")
    if not after["registered"]:
        reasons.append("worktree-unregistered")
    # One repository keeps one administrative record per checkout.
    distinct = same and before["admin"] != after["admin"]
    return repository, level("separate" if distinct else "uncertain" if reasons else "continuous",
                             *reasons)


def compare(prior, current, evidence):
    known, renumbered = carried(prior, current)
    repository, checkout = git_levels(known, current)
    return dict(seen=current, device=evidence["device"], renumbered=renumbered,
                levels=dict(repository=repository, checkout=checkout,
                            project=project_level(known, current, evidence), intent=None))


def intent_level(prior, row):
    relation = row["levels"]["project"]["relation"]
    if relation != "continuous":
        return level(relation)
    old, new = prior["identities"]["intent"], row["seen"]["identities"]["intent"]
    if old["genesis"] is None or new["genesis"] is None:
        return level("uncertain", "history-unconfirmed")
    same = all(old[key] == new[key] for key in ("plan_id", "genesis"))
    return level("continuous") if same else level("separate", "intent-changed")


def conclude(prior, row):
    levels = row["levels"]
    if levels["project"]["relation"] == "separate":
        # With a different project inside, changed containers are not successors either.
        for name in ("repository", "checkout"):
            item = levels[name]
            if item and item["relation"] == "uncertain" and name + "-changed" in item["reasons"]:
                item["relation"] = "separate"
    levels["intent"] = intent_level(prior, row)
    judged = [levels[name] for name in ("repository", "checkout", "project") if levels[name]]
    row["relation"] = max((item["relation"] for item in judged), key=RELATIONS.index)
    row["reasons"] = list(dict.fromkeys(reason for item in judged for reason in item["reasons"]))


def one_place(rows):
    """One project instance has one location. A verified one rules out the others."""
    found = {row["seen"]["root"] for row in rows
             if row["levels"]["project"]["relation"] == "continuous"}
    for row in rows:
        project, here = row["levels"]["project"], row["seen"]["root"] in found
        if len(found) > 1 and here:
            row["levels"]["project"] = level("uncertain", "successor-ambiguous")
        elif len(found) == 1 and not here and project["relation"] == "uncertain":
            row["levels"]["project"] = level("separate", *project["reasons"], "original-verified")


def last_known_status(prior, row):
    """Missing data proves absence only where the original device still answers."""
    status, relation = row["seen"]["status"], row["relation"]
    if relation == "continuous":
        return "verified"
    missing = status in ("absent", "no-project")
    if status == "unreachable" or missing and row["device"] != device(prior["root"]):
        return "unreachable"
    return "absent" if missing else "replaced" if relation == "separate" else "uncertain"


def invalidated(prior, row):
    """Name what a holder of the prior observation must read again before use."""
    if row["relation"] != "continuous":
        return ["all"]
    seen = row["seen"]
    old, new = prior["identities"], seen["identities"]
    claims = [{item["node_id"]: item["claim"] for item in side["tasks"]} for side in (old, new)]
    changes = dict(location=prior["path"] != seen["path"], device=row["renumbered"],
                   repository=(old["repository"] is None) != (new["repository"] is None),
                   intent=row["levels"]["intent"]["relation"] != "continuous",
                   claims=claims[0] != claims[1], revision=prior["revision"] != seen["revision"])
    return [name for name, changed in changes.items() if changed]


def task_rows(prior, row):
    relation = row["levels"]["intent"]["relation"]
    now = {item["node_id"]: item["claim"] for item in row["seen"]["identities"]["tasks"]}
    known = relation == row["relation"] == "continuous"
    return [dict(node_id=item["node_id"], relation=relation, claim=None if not known
                 else "absent" if item["node_id"] not in now
                 else "unchanged" if now[item["node_id"]] == item["claim"] else "changed")
            for item in prior["identities"]["tasks"]]


def decide(prior, target, others=(), last_known=None, *, decided_at):
    """Compare a verified live prior with places read now, as (observation, evidence).

    Evidence holds the nearest reachable device, running ledger hashes and
    committed event references. The result identifies places and grants nothing.
    """
    check_prior(prior)
    rows = {}
    for seen, evidence in (target, *others, *([last_known] if last_known else ())):
        if seen["path"] not in rows:
            rows[seen["path"]] = compare(prior, check(seen), evidence)
    one_place(rows.values())
    for row in rows.values():
        conclude(prior, row)
    here = rows[target[0]["path"]]
    old = rows[last_known[0]["path"]] if last_known else None
    held = [path for path, row in rows.items() if row["relation"] == "continuous"]
    return dict(
        schema=DECISION, authority=AUTHORITY, decided_at=text(decided_at),
        prior={key: prior[key] for key in ("path", "observed_at", "guard")},
        target={key: here["seen"][key] for key in ("path", "status", "guard")},
        relation=here["relation"], reasons=here["reasons"], levels=here["levels"],
        tasks=task_rows(prior, here), invalidated=invalidated(prior, here),
        last_known=old and dict(path=prior["path"], status=last_known_status(prior, old)),
        successor=held[0] if held else None,
        review=[path for path, row in rows.items()
                if row["relation"] == "uncertain" and row["seen"]["status"] != "absent"],
        candidates=[dict(path=path, relation=row["relation"], reasons=row["reasons"])
                    for path, row in rows.items() if row is not here])
