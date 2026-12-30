"""Who may establish, revise or retire a project rule. Pure values only.

A candidate plan asks through rule_proposals. Whom it names and what it asks for
carry no weight. The quoted source decides what can be recorded without anyone's
approval. An owner's approval of the exact preview raises that, and so does a
policy document whose content the owner approved. Records are append-only.
"""
from __future__ import annotations

import copy
import hashlib
from itertools import takewhile
from pathlib import PurePosixPath
import re

from pyramid_errors import PyramidError
from pyramid_probe_spec import probe_errors
from pyramid_verification import _relative, digest

SCHEMA = "pyramid-rules-v1"
VIEW = "pyramid-rule-view-v1"
AUTHORITIES = ("observed", "established", "mandatory")  # weakest first
LEVELS = ("intent", "component", "project")  # narrowest first
KINDS = ("owner", "intent", "document", "observation")
INTENT_TEXTS = ("statement", "constraints", "non_goals")
QUESTIONS = ("source-unverified", "authority-not-approved", "scope-not-approved")
SCOPE = ("level", "components", "paths")
RULE_ID = re.compile(r"RULE-[A-Z0-9](?:[A-Z0-9-]{0,78}[A-Z0-9])?")
SHA = re.compile(r"[a-f0-9]{64}")
COMMIT = re.compile(r"[a-f0-9]{40}(?:[a-f0-9]{24})?")
TEXT, ITEMS, REQUESTS = 2000, 20, 50
MAX_RULES = 64
MAX_ENTRIES = 4096
# What may follow a rule ID in a policy document. Anything else leaves the rule unclear.
LABELS = {
    "": "statement",
    **dict.fromkeys(("evidence", "obligation", "verification", "verification obligation",
                     "证据", "义务", "验证", "验证义务"), "obligation"),
    **dict.fromkeys(("exception", "exceptions", "counterexample", "counterexamples", "例外", "反例"), "exception")}

COMMON = ("id", "action", "base_revision", "source", "decision", "reason")
ASKED = ("statement", "scope", "authority")
EXECUTION = ("probe", "allow_exception")
OPTIONAL = ("obligation", "counterexamples", "conflicts_with", "policy", "replaced_by", *EXECUTION)
CONTENT = ("status", "statement", "source", "decision", "scope", "authority", "obligation",
           "counterexamples", "conflicts_with", "policy", "replaced_by", "reason")
RECORD = ("revision", *CONTENT, "authorization", "requested", "unresolved", "recorded")


# Shape ---------------------------------------------------------------------

def _text(value):
    return isinstance(value, str) and bool(value.strip()) and len(value) <= TEXT and "\0" not in value


def _texts(value):
    return (isinstance(value, list) and len(value) <= ITEMS and all(map(_text, value))
            and len(set(value)) == len(value))


def _ids(value):
    return _texts(value) and all(map(RULE_ID.fullmatch, value))


def _count(value, least):
    return type(value) is int and value >= least


def _generated(path):
    """Pyramid's own output cannot vouch for a rule. Compare as macOS would."""
    parts = PurePosixPath(path.strip().casefold()).parts
    return bool({".pyramid", ".git"} & set(parts)) or ("docs", "tasks") in zip(parts, parts[1:])


def _shape(value, required, optional=()):
    """Closed objects. An extra field could be read as an approval."""
    if not isinstance(value, dict):
        return ["must be an object"]
    missing = sorted(set(required) - set(value))
    extra = sorted(map(str, set(value) - set(required) - set(optional)))
    return ((["is missing " + ", ".join(missing)] if missing else [])
            + (["has unsupported fields: " + ", ".join(extra)] if extra else []))


def _source_errors(source, resolved=()):
    errors = _shape(source, ("kind", "location", "quote", *resolved))
    if errors:
        return ["source " + error for error in errors]
    kind, location = source["kind"], source["location"]
    if kind not in KINDS:
        errors.append("source.kind must be one of " + ", ".join(KINDS))
    if not _text(location) or not _text(source["quote"]):
        errors.append("source.location and source.quote must be text")
    elif kind == "document" and (not _relative(location) or _generated(location)):
        errors.append("source.location must be a project file, not Pyramid or Git output")
    elif kind == "intent" and location not in INTENT_TEXTS:
        errors.append("source.location must be one of " + ", ".join(INTENT_TEXTS))
    return errors


def _content_errors(item):
    """Checks that a request and its record share once their fields are known."""
    errors = []

    def need(condition, message):
        if not condition:
            errors.append(message)

    decision, scope = item["decision"], item["scope"]
    errors += ["decision " + error for error in _shape(decision, ("maker", "basis"))]
    need(errors or (_text(decision["maker"]) and _text(decision["basis"])),
         "decision.maker and decision.basis must be text")
    need(_text(item["statement"]) and _text(item["reason"]), "statement and reason must be text")
    need(item["obligation"] is None or _text(item["obligation"]), "obligation must be text")
    need(item["authority"] in AUTHORITIES, "authority must be one of " + ", ".join(AUTHORITIES))
    need(item["authority"] != "mandatory" or item["obligation"],
         "a mandatory rule needs an obligation: what evidence demonstrates compliance")
    need(type(item.get("allow_exception", False)) is bool, "allow_exception must be a Boolean")
    if "probe" in item:
        errors.extend(probe_errors(item["probe"]))
    problems = _shape(scope, ("level",), ("components", "paths"))
    errors += ["scope " + problem for problem in problems]
    if not problems:
        parts = [scope.get("components", []), scope.get("paths", [])]
        need(scope["level"] in LEVELS, "scope.level must be one of " + ", ".join(LEVELS))
        need(all(map(_texts, parts)), "scope.components and scope.paths must be lists of distinct text")
        need(scope["level"] != "component" or any(parts), "a component scope names components or paths")
    need(_texts(item["counterexamples"]), "counterexamples must be a list of distinct text")
    need(_ids(item["conflicts_with"]), "conflicts_with must list distinct rule IDs")
    need(isinstance(item["policy"], bool), "policy must be true or false")
    need(item["replaced_by"] is None or _ids([item["replaced_by"]]), "replaced_by must be a rule ID")
    return errors


def _request_errors(item):
    if not isinstance(item, dict):
        return ["must be an object"]
    retire = item.get("action") == "retire"
    errors = _shape(item, COMMON if retire else (*COMMON, *ASKED), ("replaced_by",) if retire else OPTIONAL)
    if errors:
        return errors
    # A retirement keeps the wording it ends, so only its own words are checked.
    filled = _filled({"statement": "-", "scope": {"level": "intent"}, "authority": "observed", **item})
    errors = _source_errors(item["source"]) + _content_errors(filled)
    if not _ids([item["id"]]):
        errors.append("id must look like RULE-NAME")
    if errors:
        return errors
    if item["action"] not in ("record", "revise", "retire"):
        errors.append("action must be record, revise or retire")
    elif not _count(item["base_revision"], 0) or (item["base_revision"] == 0) != (item["action"] == "record"):
        errors.append("base_revision is 0 for record and the current revision otherwise")
    if item["id"] in (*filled["conflicts_with"], filled["replaced_by"]):
        errors.append("a rule cannot conflict with or replace itself")
    if filled["replaced_by"] and not retire:
        errors.append("replaced_by belongs to retire")
    if set(EXECUTION).intersection(item) and (item["authority"] != "mandatory" or filled["policy"]):
        errors.append("Only a mandatory obligation can specify a probe or allow exceptions")
    if filled["policy"] and filled["source"]["kind"] != "document":
        errors.append("policy needs a document source")
    if filled["policy"] and filled["authority"] == "observed":
        errors.append("policy needs established or mandatory authority. Its rules cannot exceed it")
    return errors


def proposal_errors(plan):
    """Check requests when they are submitted. A stored plan stays readable."""
    if "rule_proposals" not in plan:
        return []
    items = plan["rule_proposals"]
    if not isinstance(items, list) or len(items) > REQUESTS:
        return [f"rule_proposals must be an array of at most {REQUESTS} items"]
    errors, seen = [], set()
    for index, item in enumerate(items):
        problems = _request_errors(item)
        if not problems and item["id"] in seen:
            problems = [f"{item['id']} is proposed twice in one submission"]
        if not problems:
            seen.add(item["id"])
        errors += [f"rule_proposals[{index}]: {problem}" for problem in problems]
    return errors


def _record_errors(item, revision):
    errors = _shape(item, RECORD, EXECUTION)
    if errors:
        return errors
    source, grant, recorded, asked = item["source"], item["authorization"], item["recorded"], item["requested"]
    errors = (_source_errors(source, ("revision", "commit", "verified")) + _content_errors(item)
              + ["scope " + error for error in _shape(item["scope"], SCOPE)])
    if errors:
        return errors

    def need(condition, message):
        if not condition:
            errors.append(message)

    need(item["revision"] == revision and type(item["revision"]) is int, "revisions must be consecutive from 1")
    need(item["status"] in ("active", "retired"), "status must be active or retired")
    need(isinstance(source["verified"], bool)
         and (source["revision"] is None or _sha256(source["revision"]))
         and (source["commit"] is None or isinstance(source["commit"], str) and COMMIT.fullmatch(source["commit"])),
         "source revision is invalid")
    kind = grant.get("kind") if isinstance(grant, dict) else None
    need(grant is None
         or kind == "owner" and not _shape(grant, ("kind", "approved_by", "approval_reference", "rules_sha256"))
         and _text(grant["approved_by"]) and _text(grant["approval_reference"])
         and isinstance(grant["rules_sha256"], str) and SHA.fullmatch(grant["rules_sha256"])
         or kind == "policy" and not _shape(grant, ("kind", "rule", "revision"))
         and _ids([grant["rule"]]) and _count(grant["revision"], 1), "authorization is invalid")
    if set(EXECUTION).intersection(item):
        need(kind == "owner" and item["authority"] == "mandatory",
             "A probe or exception permission needs explicit owner authorization")
    # The invariants the whole contract rests on. A record cannot claim more.
    need(grant or item["scope"]["level"] == "intent", "a scope beyond one intent needs an authorization")
    need(grant or item["authority"] == "observed"
         or item["authority"] == "established" and source["kind"] == "intent" and source["verified"]
         and _own_words(item),
         f"{item['authority']} needs an authorization")
    need(asked is None or not _shape(asked, ("authority", "scope")) and not _shape(asked["scope"], SCOPE)
         and not _content_errors({**item, **asked}), "requested is invalid")
    need(isinstance(item["unresolved"], list)
         and all(not _shape(question, ("code", "question")) and question["code"] in QUESTIONS
                 and isinstance(question["question"], str) and question["question"]
                 for question in item["unresolved"]), "unresolved is invalid")
    need(not _shape(recorded, ("at", "actor", "plan_id", "plan_revision", "proposal_sha256"))
         and all(isinstance(recorded[key], str) and recorded[key] for key in ("at", "actor", "plan_id"))
         and _count(recorded["plan_revision"], 1)
         and isinstance(recorded["proposal_sha256"], str) and SHA.fullmatch(recorded["proposal_sha256"]),
         "recorded is invalid")
    return errors


def record_errors(state):
    if "rules" not in state:
        return []
    container = state["rules"]
    if _shape(container, ("schema", "records")) or container["schema"] != SCHEMA:
        return [f"state.rules must be a {SCHEMA} object"]
    if not isinstance(container["records"], dict) or not container["records"]:
        return ["state.rules.records must hold at least one rule"]
    errors = []
    for rid, chain in container["records"].items():
        if not _ids([rid]) or not isinstance(chain, list) or not chain:
            errors.append(f"state.rules: invalid rule {rid}")
            continue
        for index, item in enumerate(chain, 1):
            errors += [f"state.rules {rid} revision {index}: {problem}" for problem in _record_errors(item, index)]
    return errors


def _observation_paths(files):
    return (isinstance(files, dict) and len(files) <= MAX_ENTRIES
            and all(_relative(path) and SHA.fullmatch(value) for path, value in files.items()))


def _observation_valid(row, fields):
    optional = ("attributions",) if "observed" in fields else ()
    return (not _shape(row, ("revision", "version", *fields), optional)
            and _count(row["revision"], 1) and _count(row["version"], 1))


def task_record_errors(node, item):
    """Validate remembered input digests and historical decisions, never grant authority from them."""
    try:
        for rid, value in item.get("rule_inputs", {}).items():
            if not RULE_ID.fullmatch(rid):
                raise ValueError
            if value is None:
                continue
            if isinstance(value, dict):
                if not _observation_valid(value, ("files",)) or not _observation_paths(value["files"]):
                    raise ValueError
            elif not SHA.fullmatch(value):
                raise ValueError
        changes = item.get("rule_changes", [])
        if isinstance(changes, dict):
            for rid, row in changes.items():
                if not RULE_ID.fullmatch(rid):
                    raise ValueError
                if row is None:
                    continue
                if (not _observation_valid(row, ("started", "paths", "observed"))
                        or not _count(row["started"], 1) or row["started"] >= row["version"]):
                    raise ValueError
                assigned = row.get("attributions", [])
                if (not isinstance(assigned, list) or len(assigned) > MAX_ENTRIES
                        or len(set(assigned)) != len(assigned) or not all(map(SHA.fullmatch, assigned))):
                    raise ValueError
                paths = row["paths"]
                if (not isinstance(paths, list) or not 1 <= len(paths) <= MAX_ENTRIES
                        or len(set(paths)) != len(paths) or not all(map(_relative, paths))
                        or not _observation_paths(row["observed"]) or not set(row["observed"]).issubset(paths)):
                    raise ValueError
        elif (not isinstance(changes, list) or len(set(changes)) != len(changes)
                or not all(map(RULE_ID.fullmatch, changes))):
            raise ValueError
        if "rule_decisions" in item:
            rows = item["rule_decisions"]
            if not isinstance(rows, list) or not rows:
                raise ValueError
            fields = ("node", "id", "revision", "fingerprint", "proof_id", "status", "reason")
            for row in rows:
                extra = ("exception_id", "expires_at") if row.get("status") == "exception" else ()
                if (_shape(row, (*fields, *extra)) or not _count(row["revision"], 1)
                        or not _text(row["node"]) or not _text(row["reason"])
                        or not RULE_ID.fullmatch(row["id"]) or not SHA.fullmatch(row["fingerprint"])
                        or row["status"] not in ("advisory", "passed", "exception")):
                    raise ValueError
                if row["status"] == "passed":
                    if not re.fullmatch(r"PROBE-[0-9a-f]{64}", row["proof_id"]):
                        raise ValueError
                elif row["proof_id"] is not None:
                    raise ValueError
                if extra and (not SHA.fullmatch(row["exception_id"]) or not _text(row["expires_at"])):
                    raise ValueError
    except (AttributeError, KeyError, TypeError, ValueError):
        return [f"{node}: invalid rule inputs, changes or decisions"]
    return []


def exception_errors(plan, state, node, grants):
    """Validate surviving authorities even when the rule has since been retired."""
    from datetime import datetime
    if not isinstance(grants, dict) or not grants:
        return [f"{node}: invalid rule exceptions"]
    fields = ("rule", "revision", "id", "node", "candidate_sha256", "project_sha256", "plan_id",
              "actor", "reason", "approved_by", "approval_reference", "preview_sha256", "granted_at", "expires_at")
    for rid, grant in grants.items():
        try:
            if _shape(grant, fields) or not _count(grant["revision"], 1):
                raise ValueError
            record = records(state["rules"])[rid][grant["revision"] - 1]
            auth = record.get("authorization") or {}
            start, until = (datetime.fromisoformat(grant[k].replace("Z", "+00:00"))
                            for k in ("granted_at", "expires_at"))
            if not (record.get("allow_exception") is True and record["status"] == "active"
                    and auth.get("kind") == "owner" and grant["approved_by"] == auth["approved_by"]
                    and grant["actor"].strip().casefold() != grant["approved_by"].strip().casefold()
                    and grant["node"] == node and grant["rule"] == rid and grant["plan_id"] == plan["plan_id"]
                    and all(_text(grant[k]) for k in ("actor", "approval_reference", "reason"))
                    and start.tzinfo and until.tzinfo and start < until
                    and all(SHA.fullmatch(grant[k]) for k in ("candidate_sha256", "project_sha256", "preview_sha256"))
                    and grant["id"] == digest({k: v for k, v in grant.items() if k != "id"})):
                raise ValueError
        except (AttributeError, TypeError, IndexError, KeyError, ValueError, OverflowError):
            return [f"{node}: invalid exception for {rid}"]
    return []


# Sources -------------------------------------------------------------------

def _sha256(value):
    return isinstance(value, str) and value.startswith("sha256:") and SHA.fullmatch(value[7:])


def _plain(text):
    return " ".join(text.split())


def _filled(item):
    """Spell out what a request left to its default."""
    return {"obligation": None, "counterexamples": [], "conflicts_with": [], "policy": False,
            "replaced_by": None, **item}


def documents_needed(*groups):
    """Project files that these requests or records quote."""
    return sorted({item["source"]["location"] for group in groups for item in group
                   if item["source"]["kind"] == "document"})


def _resolve(plan, source, documents):
    """Find the quoted words. Only the runtime states a revision."""
    kind, location, quote = source["kind"], source["location"], _plain(source["quote"])
    revision, commit, found = "sha256:" + hashlib.sha256(quote.encode()).hexdigest(), None, False
    if kind == "intent":
        texts = plan["intent"][location]
        found = quote in map(_plain, [texts] if isinstance(texts, str) else texts)
    elif kind == "document":
        document = documents.get(location)
        revision, commit = (document["revision"], document["commit"]) if document else (None, None)
        found = document is not None and quote in _plain(document["text"])
    return {"kind": kind, "location": location, "quote": source["quote"],
            "revision": revision, "commit": commit, "verified": found}


def _place(item):
    """One passage states one rule, however often it is read or reworded."""
    source = item["source"]
    return source["kind"], source["location"], _plain(source["quote"]), item["policy"]


def _passages(text):
    """(indent, words) of each paragraph and list item.

    NUL stands for what states nothing: headings, code and comments. It still
    counts as part of the item it is nested in.
    """
    blocks, current, fence, gap = [], None, "", True
    text = re.sub(r"<!--.*?(?:-->|\Z)", "\0", text, flags=re.S)
    for raw in text.expandtabs(4).splitlines():
        line, depth = raw.strip(), len(raw) - len(raw.lstrip())
        opening = re.match(r"(`{3,})[^`]*$|(~{3,})", line)
        if fence:
            if re.fullmatch(re.escape(fence[0]) + "{%d,}" % len(fence), line):
                fence, gap = "", True
        elif not line:
            current, gap = None, True
        elif opening or gap and depth >= 4 or re.match(r"#{1,6}(\s|$)", line):
            current, gap, fence = None, True, (opening[1] or opening[2]) if opening else ""
            blocks.append((depth, ["\0"]))
        else:
            marker = re.match(r"(?:[-*+]|\d{1,9}[.)])\s+", line)
            if marker or current is None:
                current = []
                blocks.append((depth, current))
            current.append(line[marker.end():] if marker else line)
            gap = False
    return [(depth, _plain(" ".join(lines))) for depth, lines in blocks]


def _named(text, rid):
    """What a policy states by this ID: (statement, obligation, exceptions). None if that is unclear.

    A passage that mentions the rule in any other way may change it, so it leaves the rule unclear.
    """
    name = re.escape(rid) + r"(?![A-Za-z0-9-])"
    starts, mention = r"[*_`]*" + name, re.compile(r"(?<![A-Za-z0-9-])" + name, re.I)
    blocks, found = _passages(text), {"statement": [], "obligation": [], "exception": []}
    for index, (depth, passage) in enumerate(blocks):
        if not mention.search(passage):
            continue
        match = re.fullmatch(starts + r"([^:：]{0,40})[:：][*_`]*\s*(.+)", passage)
        kind = LABELS.get(match[1].strip(" *_`").casefold()) if match else None
        if kind is None:
            return None
        # A nested exception belongs to the item above it.
        below = takewhile(lambda block: block[0] > depth, blocks[index + 1:])
        found[kind].append(" ".join([match[2], *(words for _, words in below if not re.match(starts, words))]))
    if len(found["statement"]) != 1:
        return None
    return found["statement"][0], " ".join(found["obligation"]), sorted(found["exception"])


# Decisions -----------------------------------------------------------------

def records(container):
    return container["records"] if container else {}


def in_force(item, plan_id):
    return item["status"] == "active" and (item["scope"]["level"] != "intent"
                                           or item["recorded"]["plan_id"] == plan_id)


def _within(scope, ceiling):
    return LEVELS.index(scope["level"]) <= LEVELS.index(ceiling["level"]) and all(
        not ceiling[part] or (scope[part] and set(scope[part]) <= set(ceiling[part]))
        for part in ("components", "paths"))


def _designations(latest, source, plan_id):
    """Approved policies for this file, whatever content they were approved for."""
    return [(rid, item) for rid, item in sorted(latest.items())
            if source["kind"] == "document" and item["policy"] and item["source"]["location"] == source["location"]
            and (item.get("authorization") or {}).get("kind") == "owner" and in_force(item, plan_id)]


def _own_words(item):
    """A paraphrase or an exemption is the proposer's decision, not the source's."""
    return _plain(item["statement"]) == _plain(item["source"]["quote"]) and not item["counterexamples"]


def _supported(rid, wanted, latest, documents, plan_id):
    """What the source supports by itself: authority, scope, policy basis, and why not more."""
    source, scope, place = wanted["source"], wanted["scope"], wanted["source"]["location"]
    local = {**scope, "level": "intent"}
    if not source["verified"] or wanted["policy"]:
        return "observed", local, None, ""
    if source["kind"] == "intent":
        return (("established", local, None, "") if _own_words(wanted) else
                ("observed", local, None, " Its statement or exceptions differ from the quoted words."))
    approved = _designations(latest, source, plan_id)
    pinned = [(name, item) for name, item in approved if item["source"]["revision"] == source["revision"]]
    if not pinned:
        return "observed", local, None, "".join(f" {place} changed after {name} was approved." for name, _ in approved)
    name, policy = min(pinned, key=lambda pair: (not _within(scope, pair[1]["scope"]),
                                                 -AUTHORITIES.index(pair[1]["authority"])))
    scope = scope if _within(scope, policy["scope"]) else local
    # A policy decides exactly what it states by this ID, within what it was approved for.
    statement, obligation, exceptions = _named(documents[place]["text"], rid) or (None, None, None)
    if (_plain(wanted["statement"]) != statement or sorted(map(_plain, wanted["counterexamples"])) != exceptions
            or not _within(scope, policy["scope"])):
        return "observed", local, None, (f" {name} does not cover it: {place} must state {rid} once, in exactly "
                                         "these words, and label every other mention of it.")
    basis = {"kind": "policy", "rule": name, "revision": policy["revision"]}
    if not obligation or _plain(wanted["obligation"] or "") != obligation:
        return "established", scope, basis, f" {place} does not state this obligation as evidence for {rid}."
    return policy["authority"], scope, basis, f" {name} is itself {policy['authority']}."


def _questions(wanted, authority, scope, why=""):
    source, asked = wanted["source"], []
    if not source["verified"] and source["kind"] in ("intent", "document"):
        asked.append(("source-unverified", f"The quoted words are not in {source['location']}. "
                                           "Where is this decision recorded?"))
    if authority != wanted["authority"]:
        asked.append(("authority-not-approved", f"Does the owner approve this rule as {wanted['authority']}"
                      + (", with its obligation?" if wanted["authority"] == "mandatory" else "?") + why))
    if scope != wanted["scope"]:
        asked.append(("scope-not-approved", "Does the owner approve this rule beyond the current intent?"))
    return [{"code": code, "question": question} for code, question in asked]


def _wanted(request, current, source):
    if request["action"] == "retire":
        content = {**copy.deepcopy({key: current[key] for key in CONTENT}),
                   "status": "retired", "replaced_by": request.get("replaced_by")}
    else:
        filled, scope = _filled(request), request["scope"]
        content = {**copy.deepcopy({key: filled[key] for key in CONTENT if key in filled}), "status": "active",
                   "scope": {"level": scope["level"], "components": list(scope.get("components", [])),
                             "paths": list(scope.get("paths", []))}}
    content.update(source=source, decision=dict(request["decision"]), reason=request["reason"])
    extra = current if request["action"] == "retire" else request
    return {**{key: content[key] for key in CONTENT},
            **{key: copy.deepcopy(extra[key]) for key in EXECUTION if key in extra}}


def _unchanged(current, wanted):
    same = ("status", "statement", "scope", "authority", "obligation", "counterexamples", "conflicts_with")
    return (all(current.get(key) == wanted.get(key) for key in (*same, *EXECUTION))
            and not (wanted["policy"] and current["source"]["revision"] != wanted["source"]["revision"]))


def _decide(plan, request, chain, latest, documents):
    """Return why nothing changes, or the change and what it records unapproved."""
    rid, current, key = request["id"], chain[-1] if chain else None, digest(request)
    base = current["revision"] if current else 0
    active = current is not None and current["status"] == "active"
    wanted = None
    if key in {item["recorded"]["proposal_sha256"] for item in chain}:
        # Plans keep old requests. Answer those before looking at anything newer.
        if current["recorded"]["proposal_sha256"] != key or not current["requested"]:
            return "same-proposal"
        standing = "same-proposal"
    else:
        standing = None
        if request["action"] == "retire":
            if current and not active:
                return "already-retired"
        else:
            place = _place(_filled(request))
            twins = [name for name, item in sorted(latest.items()) if name != rid and _place(item) == place
                     and ("recorded" not in item or in_force(item, plan["plan_id"]))]
            if current is None and twins:
                return "duplicate-of:" + twins[0]
            if active and _place(current) == place:
                standing = "same-source"
            elif place in map(_place, chain):
                standing = "earlier-source"
        if request["base_revision"] != base:
            if standing:
                return standing
            raise PyramidError(
                f"{rid} is based on revision {request['base_revision']}, but "
                + (f"revision {base} is current" if base else "no revision is recorded")
                + ". Read inspect --rules and submit the change again")
    wanted = _wanted(request, current, _resolve(plan, request["source"], documents))
    controlled = current is not None and current["authority"] != "observed"
    change = {"id": rid, "action": request["action"], "from_revision": base, "to_revision": base + 1,
              "current": copy.deepcopy({name: current[name] for name in (*CONTENT, *EXECUTION) if name in current}) if current else None,
              "record": wanted}
    if request["action"] == "retire":
        granted = None if controlled else {**wanted, "authorization": None, "requested": None, "unresolved": []}
        return {**change, "needs_approval": controlled, "without_approval": _summary(granted)}, granted, key
    if standing and _unchanged(current, wanted):
        return standing
    # A policy passage describes an obligation. It cannot authorize executing a
    # program or delegating an exception. Both require this exact owner preview.
    if set(EXECUTION).intersection(wanted):
        return {**change, "needs_approval": True, "without_approval": None}, None, key
    authority, scope, basis, why = _supported(rid, wanted, latest, documents, plan["plan_id"])
    authority = min(authority, wanted["authority"], key=AUTHORITIES.index)
    granted = {**wanted, "authority": authority, "scope": scope,
               "authorization": basis if authority != "observed" else None,
               "requested": {"authority": wanted["authority"], "scope": wanted["scope"]}
               if (authority, scope) != (wanted["authority"], wanted["scope"]) else None,
               "unresolved": _questions(wanted, authority, scope, why)}
    # A policy may restate the rule it already carries. It cannot loosen or
    # widen it, and it cannot touch one that the owner approved directly.
    restated = (basis and controlled and active and granted["requested"] is None
                and (current["authorization"] or {}).get("kind") == "policy"
                and current["source"]["location"] == wanted["source"]["location"]
                and (current["authority"], current["scope"]) == (wanted["authority"], wanted["scope"]))
    outcome = _summary(granted)
    if standing and not (standing == "same-source" and basis and (restated or not controlled)):
        outcome = {"unchanged": standing}
    elif controlled and not restated:
        outcome = granted = None
    needs = outcome is None or "unchanged" in outcome or granted["requested"] is not None
    return {**change, "needs_approval": needs, "without_approval": outcome}, granted, key


def _summary(granted):
    return copy.deepcopy({key: granted[key] for key in ("authority", "scope", "unresolved")}) if granted else None


def _refers(change):
    """Rules this request names. Retiring copies old conflicts, whose partner may be gone."""
    record = change["record"]
    if change["action"] != "retire":
        return record["conflicts_with"]
    return [record["replaced_by"]] if record["replaced_by"] else []


def _review(plan, container, documents, project=None):
    chains = records(container)
    latest = {rid: chain[-1] for rid, chain in chains.items()}
    changes, grants, unchanged = [], [], []
    for request in plan.get("rule_proposals", []):
        rid = request["id"]
        outcome = _decide(plan, request, chains.get(rid, []), latest, documents)
        if isinstance(outcome, str):
            unchanged.append({"id": rid, "revision": latest[rid]["revision"] if rid in chains else None,
                              "reason": outcome})
            continue
        change, granted, key = outcome
        changes.append(change)
        grants.append((granted, key))
        latest.setdefault(rid, change["record"])
    for change in changes:
        for name in _refers(change):
            if name not in latest or change["id"] != name and latest[name]["status"] != "active":
                raise PyramidError(f"{change['id']} names unknown rule {name}" if name not in latest
                                   else f"{change['id']} names retired rule {name}")
    pending = [change for change in changes if change["needs_approval"]]
    material = {"project": project, "plan_id": plan["plan_id"], "revision": plan["revision"], "changes": [
        {**{key: change[key] for key in ("id", "action", "from_revision", "to_revision")},
         # The commit only helps a reader find the text. Its digest is what counts.
         "record": {**change["record"], "source": {**change["record"]["source"], "commit": None}},
         "refers_to": {name: latest[name].get("revision", 0) for name in _refers(change)}}
        for change in pending]}
    report = {"changes": changes, "unchanged": unchanged,
              "approval_required": any(change["without_approval"] is None for change in changes),
              "rules_sha256": digest(material) if pending else None}
    return report, grants


def preview(plan, container, documents, *, project=None):
    return _review(plan, container, documents, project)[0]


def _check_approval(plan, actor, approval, expected):
    names = ("approved_by", "approval_reference", "rules_sha256")
    if not all(_text(approval.get(name)) for name in names):
        raise PyramidError("Approving rules requires --approved-by, --approval-reference and --approved-rules-sha256")
    if approval["approved_by"].strip().casefold() == actor.strip().casefold():
        raise PyramidError(f"{actor} submitted these rules and cannot approve them")
    reference = approval["approval_reference"].strip()
    if _generated(reference) or reference in {node["id"] for node in plan["nodes"]}:
        raise PyramidError("The approval reference must name the owner's decision, not a Pyramid result")
    if expected is None or approval["rules_sha256"] != expected:
        raise PyramidError("Approved rules hash does not match the current preview; preview and approve again")


def approval_of(approved_by, approval_reference, rules_sha256):
    """One approval covers one preview. Partial flags are refused when it is used."""
    values = {"approved_by": approved_by, "approval_reference": approval_reference, "rules_sha256": rules_sha256}
    return values if any(value is not None for value in values.values()) else None


def event_payload(report, approval=None, moved=()):
    """What an event changed. Nothing at all when no rule was touched."""
    recorded = [{key: item[key] for key in ("id", "revision", "action", "authority")} for item in report["recorded"]]
    if not recorded and not moved:
        return {}
    return {"rules": {"recorded": recorded, "carried": list(moved),
                      **({"approval": approval} if approval else {})}}


def settle(plan, container, documents, *, actor, at, approval=None, project=None):
    """Apply the requests in this plan. Raise before the caller writes anything."""
    report, grants = _review(plan, container, documents, project)
    if approval is not None:
        _check_approval(plan, actor, approval, report["rules_sha256"])
    chains, recorded = copy.deepcopy(records(container)), []
    for change, (granted, key) in zip(report["changes"], grants):
        rid, content, outcome = change["id"], granted, change["without_approval"]
        if change["needs_approval"] and approval is not None:
            wanted = change["record"]
            content = {**wanted, "authorization": {"kind": "owner", **approval}, "requested": None,
                       "unresolved": _questions(wanted, wanted["authority"], wanted["scope"])}
        elif outcome is None:
            current = change["current"]
            if not current:
                raise PyramidError(f"{rid} needs the owner's approval of its probe and exception policy")
            raise PyramidError(
                f"{rid} is {current['authority']} by {current['source']['location']}. The {change['action']} from "
                f"{change['record']['source']['location']} needs the owner's approval of its preview")
        elif "unchanged" in outcome:
            report["unchanged"].append({"id": rid, "revision": change["from_revision"],
                                        "reason": outcome["unchanged"]})
            continue
        record = {"revision": change["to_revision"], **content, "recorded": {
            "at": at, "actor": actor, "plan_id": plan["plan_id"], "plan_revision": plan["revision"],
            "proposal_sha256": key}}
        chains.setdefault(rid, []).append({name: record[name] for name in (*RECORD, *EXECUTION) if name in record})
        recorded.append({"id": rid, "revision": record["revision"], "action": change["action"],
                         **{name: record[name] for name in ("authority", "scope", "unresolved")}})
    container = {"schema": SCHEMA, "records": chains} if chains else None
    # The actor and plan come from elsewhere. Never write what cannot be read back.
    errors = record_errors({"rules": container}) if container else []
    if errors:
        raise PyramidError("Rules cannot be recorded:\n- " + "\n- ".join(errors))
    return container, {"recorded": recorded, "unchanged": report["unchanged"]}


# Lifecycle -----------------------------------------------------------------

def carried(container):
    """Whole histories that ever reached past one intent.

    A rule the owner later narrowed or retired must travel too. Otherwise an
    older archive could bring its wider revision back.
    """
    kept = {rid: chain for rid, chain in records(container).items()
            if any(item["scope"]["level"] != "intent" for item in chain)}
    return {"schema": SCHEMA, "records": copy.deepcopy(kept)} if kept else None


def restored(current, archived):
    """An older plan returns with its local rules. Later decisions stay in force."""
    kept, merged = records(carried(current)), copy.deepcopy(records(archived))
    outgrown = records(carried(archived))
    for rid, chain in kept.items():
        older = merged.get(rid, [])
        # A local rule of the older plan may since have become a project rule on
        # the same words. Any other split means one history would be lost.
        same = older and rid not in outgrown and _place(older[-1]) in map(_place, chain)
        if chain[:len(older)] != older and not same:
            raise PyramidError(f"{rid} has one history in this project and another in the archive. "
                               "Restoring would drop one of them")
        merged[rid] = chain
    return {"schema": SCHEMA, "records": merged} if merged else None


def revisions(container):
    return [{"id": rid, "revision": chain[-1]["revision"]} for rid, chain in sorted(records(container).items())]


# Inspection ----------------------------------------------------------------

def _source_status(item, plan, documents):
    source = item["source"]
    if source["kind"] == "intent" and item["recorded"]["plan_id"] == plan["plan_id"] or source["kind"] == "document":
        now = _resolve(plan, source, documents)
        return "missing" if not now["verified"] else "same" if now["revision"] == source["revision"] else "changed"
    return "unchecked"


def _conflicts(latest, plan_id):
    pairs = {tuple(sorted((rid, other))) for rid, item in latest.items() for other in item["conflicts_with"]
             if other in latest and in_force(item, plan_id) and in_force(latest[other], plan_id)}
    result = []
    for pair in sorted(pairs):
        ranks = [AUTHORITIES.index(latest[rid]["authority"]) for rid in pair]
        winner = None if ranks[0] == ranks[1] else pair[ranks.index(max(ranks))]
        asked = None if winner else "Both stay in force. Which one does the owner retire or revise?"
        result.append({"rules": list(pair), "controlling": winner, "question": asked, "sources": [
            {key: latest[rid]["source"][key] for key in ("kind", "location", "quote", "revision")} for rid in pair]})
    return result


def view(plan, state, documents, *, context, full=False, scoped=False):
    """Bounded read model. It reports authority and never confers any."""
    chains = records(state.get("rules"))
    latest = {rid: chain[-1] for rid, chain in chains.items()}
    known = {item["recorded"]["proposal_sha256"] for chain in chains.values() for item in chain}
    places = {_place(item) for chain in chains.values() for item in chain}
    selected = sorted(latest.items())
    if not full and not scoped:
        selected = selected[:MAX_RULES]
    shown = [{"id": rid, "in_force": in_force(item, plan["plan_id"]),
              "source_status": _source_status(item, plan, documents), **copy.deepcopy(item),
              **({"history": copy.deepcopy(chains[rid][:-1])} if full else {})}
             for rid, item in selected]
    unread = [] if proposal_errors(plan) else [
        {"id": item["id"], "action": item["action"]} for item in plan.get("rule_proposals", [])
        if digest(item) not in known and (item["action"] == "retire" or _place(_filled(item)) not in places)]
    report = {"schema": VIEW, "context": context, "rules": shown,
              "conflicts": _conflicts(latest, plan["plan_id"]), "unrecorded": unread}
    if not full and not scoped:
        compact_view(report, len(latest))
    return report


def compact_view(report, rule_count):
    """Apply limits after scope selection. Never hide the presence of additional obligations."""
    for key, count in (("rules", rule_count), ("conflicts", len(report["conflicts"]))):
        report[key] = report[key][:MAX_RULES]
        if count > len(report[key]):
            report[key + "_omitted"] = count - len(report[key])
            report["next_action"] = "Run inspect --rules --full for all rules and conflicts."
