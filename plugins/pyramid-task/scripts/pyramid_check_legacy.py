"""Explain a 5.3 Check stop by the implementation or gate that produced it, and a 5.3 receipt by the version it proves.

5.3 names a stop after its whole binding: plan revision, task state, lifecycle and
route. A replan or restore changes that name. The current ledger and the local
archives keep the values that name a stop saved right after its implementation or
since the last plan change. Any other stop stays unexplained. A receipt has the
same binding, which does not tell the versions of a gate or outcome apart.
"""
from contextlib import suppress
from functools import cached_property
from itertools import product

from pyramid_errors import PyramidError
from pyramid_files import listed, load_json, project_paths
from pyramid_graph import node_map
from pyramid_model_receipts import run_binding
from pyramid_stage_context import DEFAULT_CONTEXT_BYTES
from pyramid_stage_dispatch import active_binding
from pyramid_state import (_covered_assurance_tasks, audit_mutation_guard, beyond_guard, canonical_sha256,
                           lifecycle_state)
from pyramid_storage import (event_chain_validation_errors, implementation_frontier, implementation_record,
                             load_assurance_bundle)


UNREADABLE = (PyramidError, OSError, ValueError, KeyError, TypeError, AttributeError)


def archives(paths):
    return {manifest.parent.name for manifest in paths["archives"].glob("*/manifest.json")}


def archive_state(paths, archive):
    """The sizes and times of what `recorded` reads. They change when an unreadable archive is repaired."""
    inside, found = project_paths(paths["archives"] / archive), []
    read = [inside[key] for key in ("plan", "state", "project", "baseline", "assurance")]
    with suppress(OSError):
        read += listed(inside["events"], ".json")
    for path in read:
        with suppress(OSError):
            item = path.stat()
            found.append([path.name, item.st_size, item.st_mtime_ns, item.st_ctime_ns])
    return canonical_sha256(found)


def implementations(paths):
    """Yield every ledger on disk: its archive, and the (plan ID, node, event ID, time, possible 5.3 names) in it.

    The current ledger has no archive. An unreadable one has no list, so its stops stay unexplained.
    """
    for archive in (None, *sorted(archives(paths))):
        try:
            entries = list(recorded(project_paths(paths["archives"] / archive) if archive else paths))
        except UNREADABLE:
            entries = None
        yield archive, entries


def recorded(paths):
    plan, state = load_json(paths["plan"]), load_json(paths["state"])
    if "model_policy" not in plan:
        return
    _, baseline, assurance = load_assurance_bundle(paths)
    nodes = {node["id"]: node for node in plan["nodes"]}
    events = [load_json(path) for path in listed(paths["events"], ".json")]
    # Archiving records the lifecycle under which earlier Checks ran.
    lifecycles = [lifecycle_state(state), *(e["before"] for e in events if e["type"] == "plan.archived")]
    frontier = implementation_frontier(paths)

    def names(event):
        nid = event["node"]
        # Its own event makes each name unique to one implementation of a reworked task.
        latest = {**frontier, nid: implementation_record(event)}
        # The task as it is now, then as this implementation left it.
        tasks = (plan["revision"], state["nodes"][nid]), (event["plan_revision"], event["after"])
        for (revision, item), lifecycle in product(tasks, lifecycles):
            guard = audit_mutation_guard(dict(plan, revision=revision),
                                         dict(state, lifecycle=lifecycle, nodes={**state["nodes"], nid: item}),
                                         nid, baseline, assurance, latest)
            yield canonical_sha256(run_binding(plan, "audit", nodes[nid], guard))

    for nid in nodes:
        # An outcome keeps one stop for the plan. 5.3 never saved any for it.
        yield plan["plan_id"], nid, None, None, set()
    for event in events:
        nid = event["node"]
        if event["type"] != "task.implemented" or nid not in nodes:
            continue
        # The binding of a gate covers only the work below it, so the name can mean any version of the gate.
        own = nid in _covered_assurance_tasks(plan, nodes[nid])
        yield plan["plan_id"], nid, event["id"], event["at"], set(names(event)) if own else set()
        if not own:
            yield plan["plan_id"], nid, None, None, set(names(event))


class Ledger:
    """What only the ledger tells about the version of a node, and what it proves about a receipt of 5.3. Read once."""

    def __init__(self, paths, plan, state):
        self.paths, self.plan, self.state, self.packets = paths, plan, state, {}

    @cached_property
    def events(self):
        """The newest first."""
        events = [load_json(path) for path in listed(self.paths["events"], ".json")]
        return sorted((event for event in events if isinstance(event.get("graph_version"), int)),
                      key=lambda event: event["graph_version"], reverse=True)

    @cached_property
    def complete(self):
        return not event_chain_validation_errors(self.paths)

    @property
    def restored(self):
        """The newest restore. 5.4 starts a selection generation with it. 5.3 does not, so only this event tells."""
        return next((event["id"] for event in self.events if event.get("type") == "plan.restored"), None)

    def needs_version(self, nid):
        """Git can replace a gate or a dependency without changing its report or leaving a ledger event."""
        node = node_map(self.plan)[nid]
        # A missing dependency version cannot be recovered from the node's own history or Check packet.
        return node["kind"] == "audit" or any(other != nid for other in beyond_guard(self.plan, node))

    def unproven(self, nid):
        """Explain a 5.3 result rejected by proves(), including a failed history or packet check."""
        if self.needs_version(nid):
            return (f"The 5.3.0 receipt cannot prove which version of {nid} was checked. "
                    "Run a new Check with models run --operation audit. The earlier result stays in history.")
        return (f"Nothing proves that this result concerns {nid} as it is now. 5.3 did not save which version it "
                "sent. The result and its receipt stay as history. Run models run --operation audit with the current packet.")

    def proves(self, record):
        """Whether a result with the current binding can only concern its node as it is now.

        A restore replaces the ledger, and what it replaced can have had the same binding. Otherwise the binding
        proves it for a task and the intent. A node with all its dependencies covered can still have
        had another verdict. Check the packet and the history of that node as well.
        """
        if self.needs_version(record["binding"]["node"]):
            return False
        node = node_map(self.plan)[record["binding"]["node"]]
        own = beyond_guard(self.plan, node)
        work = _covered_assurance_tasks(self.plan, node) - {self.plan["intent"]["id"]}
        if own and not self.complete:
            return False
        for event in self.events:
            nid, kind = event.get("node"), event.get("type")
            if kind == "plan.restored":
                return False
            if nid in work or kind == "plan.replanned":
                break  # It put a new time into the binding. No earlier one was the same.
            if (event.get("payload") or {}).get("model_run") == record:
                return False  # It was submitted, and that changed the node.
            if nid in own and looks_like(event["before"], self.state["nodes"][nid]):
                return False
        return not own or self.shows_current(record)

    def shows_current(self, record):
        """Whether the Check got the default packet of the node as it is now, with today's notes or without any."""
        nid, recovery = record["binding"]["node"], record.get("context_recovery")
        sent = [record.get("stage_context_sha256"),
                recovery.get("base_context_sha256") if isinstance(recovery, dict) else None]
        return any(digest and digest in sent for digest in (self.packet(nid, notes) for notes in (True, False)))

    def packet(self, nid, notes):
        """The digest of that packet, or nothing when it cannot be built. Each one is built once."""
        if (nid, notes) not in self.packets:
            digest = None
            with suppress(PyramidError, OSError):
                _, memory = active_binding(self.paths["root"], "audit", nid, DEFAULT_CONTEXT_BYTES,
                                           compare_notes=None if notes else lambda visible: [])
                digest = canonical_sha256(memory)
            self.packets[nid, notes] = digest
        return self.packets[nid, notes]


def looks_like(earlier, item):
    """Whether a packet with the one can equal a packet with the other. Only events of the node change these fields."""
    earlier = earlier.get("node", earlier)  # A reopening also saves the lifecycle.
    return all(earlier.get(key) == item.get(key) for key in ("execution", "last_result", "last_audit", "last_reopen"))
