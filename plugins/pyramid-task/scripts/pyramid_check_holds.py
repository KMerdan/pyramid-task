"""Decide whether an implementation may be sent to its Check, and keep what stopped it.

NAME.hold.json keeps the last settled stop. NAME.hold.pending exists from just before
a request until its outcome is saved. NAME identifies the implementation, or the audited
outcome of one plan, so a replan, restore or provider change cannot drop a stop. Automatic
and direct Checks both use this module. Read and write under project_lock. A stop is never
a receipt.
"""
from dataclasses import dataclass
from functools import reduce
from pathlib import Path
from uuid import uuid4

from pyramid_check_legacy import implementations
from pyramid_errors import PyramidError
from pyramid_files import fcntl, load_json, parse_time, project_lock, write_json
from pyramid_interruptions import ACTIONS, diagnose, interruption
from pyramid_local import durable
from pyramid_model_receipts import check_observation, run_binding
from pyramid_stage_dispatch import ContextRequested, check_snapshot
from pyramid_state import audit_mutation_guard, canonical_sha256
from pyramid_storage import implementation_frontier, load_assurance_bundle

WAITING = {"policy", "denied", "approval-timeout", "side-effect", "proof", "disclosure", "unconfirmed",
           "context-request"}
# These need a decision even when nobody refused.
UNDECIDED = {"unconfirmed", "context-request"}


class CheckStopped(PyramidError):
    """Carry the saved stop, so every caller reports the same record and token."""

    def __init__(self, message, stop=None):
        super().__init__(message)
        self.interruption = stop and stop.record
        self.hold_sha256 = stop and stop.token


class UnpublishedCheck(PyramidError):
    """The host answered, but its verified candidate could not be saved."""


@dataclass(frozen=True)
class Stop:
    """Everything outstanding for one implementation. The token authorizes one request for it."""
    record: dict
    token: str
    unsettled: bool  # A request may have run without a saved outcome.
    unexplained: tuple = ()  # Names of 5.3 records that may concern this implementation.

    @property
    def categories(self):
        return sorted({self.record["category"], *(["denied"] if self.record["denied"] else [])})

    @property
    def needs_decision(self):
        """A refusal, an unknown outcome or an added record. Entries can follow up any other cause."""
        return (self.record["denied"] or self.record["category"] in UNDECIDED
                or "context_recovery" in self.record)


def hold_name(plan_id, nid, event_id):
    return canonical_sha256(["check", plan_id, nid, event_id]) + ".hold.json"


def read_hold(path):
    """Rebuild a record from its known fields. Never guess about a damaged one."""
    try:
        saved = load_json(path)
        kind = saved["category"]
        # Earlier records kept only the reason. Assume a refusal unless it cannot be one.
        denied = saved.get("denied", kind not in ("approval-timeout", "unconfirmed"))
        record = interruption(kind, denied)
        identity = saved.get("hold_id") or canonical_sha256([path.name, saved])[:32]
        if type(denied) is not bool or not isinstance(identity, str) or any(
                saved.get(key) != record[key] for key in ("schema", "automatic_retry", "authorizes_action")):
            raise ValueError
    except (PyramidError, OSError, ValueError, KeyError, TypeError) as exc:
        raise CheckStopped(f"Inspect the damaged local Check record {path.name}") from exc
    context = {"context_recovery": saved["context_recovery"]} if saved.get("context_recovery") else {}
    return {**record, "hold_id": identity, **context}


def write_hold(path, record):
    (durable if fcntl is not None else write_json)(path, record)


def record_hold(path, record):
    # Even two identical stops are independent decisions.
    write_hold(path, dict(record, hold_id=uuid4().hex))


def merge(first, other):
    """Two stops of one implementation need one decision. A refusal outlives later causes."""
    if first is None or other is None:
        return first or other
    return dict(first, denied=first["denied"] or other["denied"],
                hold_id=canonical_sha256([first["hold_id"], other["hold_id"]])[:32])


def saved_hold(path):
    return read_hold(path) if path.exists() else None


def older_files(folder):
    """5.3 records have no identity. Neither has a file that nobody can read."""
    found = {}
    for path in folder.glob("*.hold.json") if folder.is_dir() else ():
        try:
            if "hold_id" in load_json(path):
                continue
        except (PyramidError, OSError, ValueError):
            pass
        found[path.name] = path
    return found


def older_holds(paths, attach=False):
    """Return 5.3 files by the holds they belong to, and the ones that no local history explains.

    A gate can have several implementations under one 5.3 name. Its file stops all of them.
    Moving a file is best effort. An unmoved or unexplained file still stops its Check.
    """
    folder = paths["meta"] / "model-runs" / "checks"
    files, owners, known = older_files(folder), {}, {}
    for plan_id, nid, event_id, digests in implementations(paths) if files else ():
        name = hold_name(plan_id, nid, event_id)
        files.pop(name, None)
        for older in {digest + ".hold.json" for digest in digests} & files.keys():
            owners.setdefault(older, set()).add(folder / name)
    for older in sorted(owners, key=lambda name: refusals_first(files[name])):
        path, holds = files.pop(older), sorted(owners[older])
        try:
            if attach:
                move_hold(path, holds)
                continue
        except (PyramidError, OSError):
            pass
        for hold in holds:
            known.setdefault(hold.name, []).append(path)
    return known, sorted(files.values())


def refusals_first(path):
    """A fixed order keeps the combined stop the same before, during and after a move."""
    try:
        return not read_hold(path)["denied"], path.name
    except CheckStopped:
        return False, path.name


def move_hold(path, holds):
    """Merge one file into each of its holds, or leave everything as it was."""
    before = {hold: saved_hold(hold) for hold in holds}
    record = read_hold(path)
    try:
        for hold, saved in before.items():
            write_hold(hold, merge(saved, record))
        path.unlink()
    except (PyramidError, OSError):
        for hold, saved in before.items():
            if saved:
                write_hold(hold, saved)
            else:
                hold.unlink(missing_ok=True)
        raise


def keep_older_holds(paths):
    """Plan changes hide what explains a 5.3 stop. Attach it to its implementation first."""
    try:
        if older_files(paths["meta"] / "model-runs" / "checks"):
            with project_lock(paths):
                older_holds(paths, attach=True)
    except (PyramidError, OSError):
        pass  # An unattached stop still applies to every implementation it may concern.


@dataclass(frozen=True)
class Check:
    """One implementation, the binding of its next Check and the files that can stop it."""
    binding: dict
    hold: Path
    older: tuple
    unexplained: tuple

    @property
    def marker(self):
        return self.hold.with_suffix(".pending")

    def stop(self):
        marker = saved_hold(self.marker)
        # Another command may have moved an older file into the hold since it was found.
        settled = reduce(merge, map(saved_hold, self.older), saved_hold(self.hold))
        record = reduce(merge, map(saved_hold, self.unexplained), merge(marker, settled))
        return record and Stop(record, canonical_sha256([self.binding, record]), marker is not None,
                               tuple(path.name for path in self.unexplained))

    def requested_context(self, stop, memory):
        """The excerpt already asked for, while the same model would get the same packet."""
        recovery = stop and stop.record.get("context_recovery")
        try:
            if recovery and recovery["base_context_sha256"] == canonical_sha256(memory):
                check_observation(self.binding, recovery["observation"])
                return recovery
        except (PyramidError, KeyError, TypeError):
            pass
        return None


def locate(paths, binding, *, frontier=None, older=None):
    """An implementation keeps its stops under its own event. Any other target keeps them for the plan."""
    if frontier is None:
        frontier = implementation_frontier(paths)
    known, unexplained = older or older_holds(paths, attach=True)
    own = frontier.get(binding["node"])
    name = hold_name(binding["plan_id"], binding["node"], own and own["event_id"])
    return Check(binding, paths["meta"] / "model-runs" / "checks" / name, tuple(known.get(name, ())),
                 tuple(path for path in unexplained if own and may_concern(path, own["at"])))


def may_concern(path, implemented):
    """A stop saved before an implementation cannot be about it. Clocks and copies are inexact."""
    at = parse_time(implemented)
    return at is None or path.stat().st_mtime + 2 >= at.timestamp()


def pending_holds(paths, plan, state, pending):
    folder = paths["meta"] / "model-runs" / "checks"
    if not pending or not folder.is_dir() or not any(folder.glob("*.hold.*")):
        return []
    _, baseline, assurance = load_assurance_bundle(paths, plan)
    frontier, older = implementation_frontier(paths), older_holds(paths)
    nodes = {node["id"]: node for node in plan["nodes"]}
    result = []
    for nid in sorted(pending):
        guard = audit_mutation_guard(plan, state, nid, baseline, assurance, frontier)
        stop = locate(paths, run_binding(plan, "audit", nodes[nid], guard, state=state),
                      frontier=frontier, older=older).stop()
        if stop:
            result.append({"node": nid, "categories": stop.categories, "hold_sha256": stop.token})
    return result


def authorize(stop, token, reference, *, resume=()):
    """Decide one dispatch for both entry points. Return the approval it spends, if any.

    `resume` names the causes that this entry may follow up without a decision.
    """
    if token is not None or reference is not None:
        if not (stop and token == stop.token and reference and reference.strip()):
            raise CheckStopped("Retry requires the current denied Check and explicit approval", stop)
        return {"hold_sha256": token, "reference_sha256": canonical_sha256(reference)}
    if stop and (stop.needs_decision or stop.record["category"] not in resume):
        note = f" No local history explains {', '.join(stop.unexplained)}." if stop.unexplained else ""
        raise CheckStopped(("Check denied. " if stop.record["denied"] else "Check stopped. ")
                           + " ".join(ACTIONS[kind] for kind in stop.categories)
                           + f"{note} hold_sha256={stop.token}", stop)
    return None


class Attempt:
    """One claimed dispatch. Spend its approval, mark each request, then save the outcome.

    The approval goes before anything else can fail. The marker goes last, once the
    outcome is saved. Whatever interrupts the process, the next request needs a decision.
    """

    def __init__(self, paths, check, stop, approval, memory, budget):
        self.paths, self.check, self.approval = paths, check, approval
        self.memory, self.budget, self.sent = memory, budget, False
        record = stop.record if stop else {}
        self.kind, self.denied = record.get("category"), record.get("denied", False)
        self.recovery = record.get("context_recovery")

    def save(self, path, kind, denied, recovery=None):
        record_hold(path, {**interruption(kind, denied), **({"context_recovery": recovery} if recovery else {})})

    def __enter__(self):
        if self.approval:
            try:
                with project_lock(self.paths):
                    self.save(self.check.hold, self.kind, self.denied, self.recovery)
            except (PyramidError, OSError) as exc:
                raise CheckStopped(f"Check not sent. Cannot record the used approval: {exc}", self.current()) from exc
        return self.gate

    def current(self):
        with project_lock(self.paths):
            return self.check.stop()

    def gate(self, worker):
        """Every request to the host passes here."""
        def send(binding, prompt, project):
            if self.approval and self.sent:
                raise PyramidError("One approval covers one request")
            with project_lock(self.paths):
                check_snapshot(project, binding, self.memory, self.budget)
                try:
                    self.save(self.check.marker, "unconfirmed", self.denied, self.recovery)
                except (PyramidError, OSError) as exc:
                    raise CheckStopped(f"Check not sent. Cannot save its pending status: {exc}") from exc
            self.sent = True
            return worker(binding, prompt, project)
        return send

    def __exit__(self, _, exc, trace):
        if exc is None:
            self.finish()
        elif isinstance(exc, (PyramidError, OSError)):
            self.fail(exc)

    def fail(self, exc):
        """Report the saved stop, which can differ from this error when a write failed."""
        message = str(exc) + (". The previous approval has been consumed" if self.approval else "")
        try:
            with project_lock(self.paths):
                self.settle(exc, diagnose(str(exc)))
        except (PyramidError, OSError) as error:
            message += f". Check remains blocked. Cannot save its outcome: {error}"
        stop = self.current()
        if stop:
            raise CheckStopped(message, stop) from exc

    def settle(self, exc, found):
        kind, denied = found["category"], self.denied or found["denied"]
        if not self.sent:
            # Nothing left this machine, so an earlier open question stays open.
            if kind not in WAITING or self.kind in UNDECIDED:
                kind = self.kind
            if (kind, denied) != (self.kind, self.denied):
                self.save(self.check.hold, kind, denied, self.recovery)
        elif isinstance(exc, ContextRequested):
            self.save(self.check.hold, "context-request", denied, exc.recovery)
            self.check.marker.unlink()
        elif isinstance(exc, UnpublishedCheck):
            pass  # The host answered. Only the marker still says so.
        elif kind in WAITING:
            if denied != self.denied:
                # Keep the refusal even when its reason cannot be saved below.
                self.save(self.check.marker, "unconfirmed", denied, self.recovery)
            self.save(self.check.hold, kind, denied, self.recovery)
            self.check.marker.unlink()
        elif not self.approval:
            self.check.marker.unlink()

    def finish(self):
        """A result answers this request. It does not reverse a refusal."""
        try:
            with project_lock(self.paths):
                if self.denied:
                    self.save(self.check.hold, "denied" if self.kind in UNDECIDED else self.kind, True)
                else:
                    self.check.hold.unlink(missing_ok=True)
                self.check.marker.unlink(missing_ok=True)
        except (PyramidError, OSError) as exc:
            raise CheckStopped(f"Check remains blocked. Cannot clear its pending status: {exc}",
                               self.current()) from exc
