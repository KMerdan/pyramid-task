"""Decide whether an implementation may be sent to its Check, and keep what stopped it.

NAME.hold.json keeps the last settled stop. NAME.hold.pending exists from just before
a request until its outcome is saved. NAME identifies the implementation, or the audited
outcome of one plan, so a replan, restore or provider change cannot drop a stop. Files
saved by 5.3 keep their names, because they also stop 5.3. OWNERS keeps whom they concern.
Automatic and direct Checks both use this module. Read and write under project_lock. A stop
is never a receipt.
"""
import re
from contextlib import suppress
from dataclasses import dataclass
from functools import reduce
from pathlib import Path
from uuid import uuid4

from pyramid_check_legacy import archives, implementations
from pyramid_errors import PyramidError
from pyramid_files import fcntl, load_json, parse_time, project_lock, write_json
from pyramid_graph import node_map
from pyramid_interruptions import ACTIONS, diagnose, interruption
from pyramid_local import durable, sync_if_supported
from pyramid_model_receipts import check_observation, run_binding
from pyramid_stage_dispatch import ContextRequested, check_snapshot
from pyramid_state import audit_mutation_guard, canonical_sha256
from pyramid_storage import implementation_frontier, load_assurance_bundle

WAITING = {"policy", "denied", "approval-timeout", "side-effect", "proof", "disclosure", "unconfirmed",
           "context-request"}
# These need a decision even when nobody refused.
UNDECIDED = {"unconfirmed", "context-request"}
OWNERS = "older-stops.json"
HOLD = re.compile(r"[a-f0-9]{64}\.hold\.json")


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
    notes: tuple = ()  # Files to inspect before deciding.

    @property
    def categories(self):
        return sorted({self.record["category"], *(["denied"] if self.record["denied"] else [])})

    @property
    def needs_decision(self):
        """A refusal, an unknown outcome or an added record. Entries can follow up any other cause."""
        return (self.record["denied"] or self.record["category"] in UNDECIDED
                or "context_recovery" in self.record)

    @property
    def message(self):
        return " ".join(("Check denied." if self.record["denied"] else "Check stopped.",
                         *(ACTIONS[kind] for kind in self.categories), *self.notes, f"hold_sha256={self.token}"))

    @property
    def report(self):
        return {"interruption": self.record, "hold_sha256": self.token}


def hold_name(plan_id, nid, event_id):
    return canonical_sha256(["check", plan_id, nid, event_id]) + ".hold.json"


def saved_hold(path):
    """Rebuild a record from its known fields. A damaged one can have been a refusal, so it counts as one."""
    try:
        saved = load_json(path)
        kind = saved["category"]
        # Earlier records kept only the reason. Assume a refusal unless it cannot be one.
        denied = saved.get("denied", kind not in ("approval-timeout", "unconfirmed"))
        record = interruption(kind, denied)
        identity = saved.get("hold_id") or file_identity(path)
        if type(denied) is not bool or not isinstance(identity, str) or any(
                saved.get(key) != record[key] for key in ("schema", "automatic_retry", "authorizes_action")):
            raise ValueError
    except (PyramidError, OSError, ValueError, KeyError, TypeError):
        try:
            return {**interruption("unconfirmed", True), "hold_id": file_identity(path), "damaged": path.name}
        except FileNotFoundError:
            return None
    context = {"context_recovery": saved["context_recovery"]} if saved.get("context_recovery") else {}
    return {**record, "hold_id": identity, **context}


def file_identity(path):
    """5.3 can save the same text twice. Each time it is another stop."""
    saved = path.stat()
    return canonical_sha256([path.name, saved.st_mtime_ns, saved.st_size])[:32]


def write_hold(path, record):
    if fcntl is None:
        write_json(path, record)
    else:
        durable(path, record, sync=sync_if_supported)


def record_hold(path, record):
    # Even two identical stops are independent decisions.
    write_hold(path, dict(record, hold_id=uuid4().hex))


def merge(first, other):
    """Two stops of one implementation need one decision. A refusal outlives later causes."""
    if first is None or other is None:
        return first or other
    return dict(first, denied=first["denied"] or other["denied"],
                hold_id=canonical_sha256([first["hold_id"], other["hold_id"]])[:32])


def older_files(folder):
    """5.3 stops by file name. Its records have no identity. Neither has a file that nobody can read."""
    found = {}
    for path in folder.glob("*.hold.json") if folder.is_dir() else ():
        try:
            if "hold_id" in load_json(path):
                continue
        except (PyramidError, OSError, ValueError):
            pass
        with suppress(FileNotFoundError):  # 5.3 deletes its record without the project lock.
            found[path.name] = file_identity(path)
    return found


def older_holds(paths, attach=False):
    """Return 5.3 files by the holds they belong to, and the ones that no local history explains.

    A gate can have several implementations under one 5.3 name. Its file stops all of them.
    A plan change can hide what explains a file, so `attach` keeps the answer. Saving it is
    best effort. Only another archive can explain a file later. Until then it stops whatever
    it may concern.
    """
    folder = paths["meta"] / "model-runs" / "checks"
    stops = older_files(folder)
    if not stops:
        return {}, []
    searched, owners = saved_owners(folder)
    owners = {name: owners.get(name, {}) for name in stops}
    # 5.3 can write a file again, and a copy can change its time. Both look like another stop,
    # so look it up again and keep the earlier answers beside it.
    unknown = {name for name, stop in stops.items() if not owners[name].get(stop)}
    if any(stops[name] not in owners[name] for name in unknown) or unknown and archives(paths) - searched:
        searched, found = search(paths, unknown)
        for name in unknown:
            owners[name][stops[name]] = sorted(found.get(name, ()))
        # Without the current ledger the answer is incomplete.
        if attach and None in searched:
            with suppress(PyramidError, OSError):
                write_hold(folder / OWNERS, {"schema": "pyramid-older-stops-v1", "stops": owners,
                                             "archives": sorted(searched - {None})})
    known = {}
    for name in sorted(stops, key=lambda name: (not (saved_hold(folder / name) or {}).get("denied"), name)):
        for hold in set().union(*owners[name].values()) - {name}:
            known.setdefault(hold, []).append(folder / name)
    return known, sorted(folder / name for name, stop in stops.items() if not owners[name][stop])


def saved_owners(folder):
    """The archives searched so far, and the holds of each stop by file. A lost or damaged answer is looked up again."""
    try:
        saved = load_json(folder / OWNERS)
        answers = [holds for stops in saved["stops"].values() for holds in stops.values()]
        if all(type(holds) is list and all(HOLD.fullmatch(hold) for hold in holds) for holds in answers):
            return set(saved["archives"]), saved["stops"]
    except (PyramidError, OSError, ValueError, KeyError, TypeError, AttributeError):
        pass
    return set(), {}


def search(paths, names):
    """The ledgers that could be read, with None for the current one, and the holds that explain each name."""
    searched, found = set(), {}
    for archive, entries in implementations(paths):
        searched.add(archive)
        for plan_id, nid, event_id, digests in entries:
            hold = hold_name(plan_id, nid, event_id)
            # A damaged file can also be a hold itself.
            for name in names & {hold, *(digest + ".hold.json" for digest in digests)}:
                found.setdefault(name, set()).add(hold)
    return searched, found


def keep_older_holds(paths):
    """Plan changes hide what explains a 5.3 stop. Keep the answer first."""
    with suppress(PyramidError, OSError):
        if older_files(paths["meta"] / "model-runs" / "checks"):
            with project_lock(paths):
                older_holds(paths, attach=True)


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
        paths = dict.fromkeys((self.marker, self.hold, *self.older, *self.unexplained))
        found = [record for record in map(saved_hold, paths) if record]
        notes = [f"Inspect the damaged record {record.pop('damaged')}." for record in found if "damaged" in record]
        notes += [f"No local history explains {path.name}." for path in self.unexplained]
        record = reduce(merge, found, None)
        return record and Stop(record, canonical_sha256([self.binding, record]), tuple(notes))

    def clear(self):
        """Drop a stop that nobody refused. While another file stops this Check, keep the spent record beside it."""
        for path in self.older:
            # A 5.3 session can have saved a refusal in the meantime.
            if not (saved_hold(path) or {}).get("denied"):
                with suppress(OSError):
                    path.unlink(missing_ok=True)
        if not any(path.exists() for path in (*self.older, *self.unexplained)):
            self.hold.unlink(missing_ok=True)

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


def audit_binding(plan, state, nid, baseline, assurance, frontier):
    guard = audit_mutation_guard(plan, state, nid, baseline, assurance, frontier)
    return run_binding(plan, "audit", node_map(plan)[nid], guard, state=state)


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
    result = []
    for nid in sorted(pending):
        binding = audit_binding(plan, state, nid, baseline, assurance, frontier)
        stop = locate(paths, binding, frontier=frontier, older=older).stop()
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
        raise CheckStopped(stop.message, stop)
    return None


class Attempt:
    """One claimed dispatch. Spend its approval, mark each request, then save the outcome.

    The approval goes before anything else can fail. The marker goes last, once the
    outcome is saved. Whatever interrupts the process, the next request needs a decision.
    """

    def __init__(self, paths, check, stop, approval, memory, budget):
        self.paths, self.check, self.approval = paths, check, approval
        self.memory, self.budget, self.sent, self.problem = memory, budget, False, None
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
                    self.check.clear()
                self.check.marker.unlink(missing_ok=True)
        except (PyramidError, OSError) as exc:
            self.problem = f"Check completed. Its next request needs a decision. Cannot clear its pending status: {exc}"

    def remaining(self):
        """What a completed request leaves for the next one."""
        stop = self.current()
        return {**({"reason": self.problem} if self.problem else {}), **(stop.report if stop else {})}
