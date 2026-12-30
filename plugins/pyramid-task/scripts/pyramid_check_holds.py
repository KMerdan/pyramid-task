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

from pyramid_check_legacy import Ledger, archive_state, archives, implementations
from pyramid_errors import PyramidError, described, sentences
from pyramid_files import fcntl, listed, load_json, parse_time, project_lock, utc_now, write_json
from pyramid_graph import node_map
from pyramid_interruptions import ACTIONS, diagnose, interruption
from pyramid_local import durable, sync_if_supported
from pyramid_model_receipts import equal_runs, run_binding
from pyramid_stage_dispatch import ContextRequested, check_snapshot
from pyramid_state import audit_mutation_guard, beyond_guard, canonical_sha256
from pyramid_storage import implementation_frontier, load_assurance_bundle

WAITING = {"policy", "denied", "approval-timeout", "side-effect", "proof", "disclosure", "unconfirmed",
           "context-request"}
# These need a decision even when nobody refused.
UNDECIDED = {"unconfirmed", "context-request"}
OWNERS = "older-stops.json"
HOLD = re.compile(r"[a-f0-9]{64}\.hold\.json")
DAY = 24 * 60 * 60


class CheckStopped(PyramidError):
    """Carry the saved stop, so every caller reports the same record and token."""

    def __init__(self, message, stop=None):
        super().__init__(" ".join((message, *(note for note in (stop.notes if stop else ()) if note not in message))))
        self.interruption = stop and stop.record
        self.hold_sha256 = stop and stop.token


class UnpublishedCheck(PyramidError):
    """The host answered, but its verified candidate could not be saved."""


@dataclass(frozen=True)
class Stop:
    """Everything outstanding for one implementation. The token authorizes one request for it."""
    record: dict
    token: str
    notes: tuple = ()  # Files to inspect and what else to know before deciding.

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


def beside(stop, *problems):
    """What to report with a completed Check: the stop that remains and the files to inspect."""
    reason = sentences(*problems, *(stop.notes if stop else ()))
    return {**({"reason": reason} if reason else {}), **(stop.report if stop else {})}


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
    saved = path.lstat()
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
    """The time of each 5.3 stop by file name. Its records have no identity. Neither has a file that nobody can read."""
    found = {}
    for path in listed(folder, ".hold.json"):
        try:
            if "hold_id" in load_json(path):
                continue
        except (PyramidError, OSError):
            pass
        with suppress(FileNotFoundError):  # 5.3 deletes its record without the project lock.
            found[path.name] = path.lstat().st_mtime_ns
    return found


def older_stops(paths, attach=False):
    """Every 5.3 stop: its file, the hold it belongs to and the time of the last implementation it can concern.

    The name of a gate stop does not tell the version of the gate. 5.3 stops every version by it, so it
    belongs to the gate and concerns each one made before 5.4 saw the file. A stop that no history explains
    has no hold. It concerns everything made before 5.4 saw the file, but at most until a day after it was
    saved. A plan change can hide what explains a file, so `attach` keeps the answers. Saving them is best
    effort. Without them the refused implementation stays stopped. Others can be stopped too, but a gate
    version made days after the refusal may not be.
    """
    folder = paths["meta"] / "model-runs" / "checks"
    files = older_files(folder)
    if not files:
        return []
    archived, saved = saved_owners(folder)
    now, searched, stops, complete = parse_time(utc_now()).timestamp(), archived, {}, True
    for name, at in files.items():
        stops[name] = stop = dict(saved.get(name) or {"hold": None, "until": 0})
        if stop.get("file") != at:
            # A new file, one that 5.3 saved again, or a copy. Clocks and file systems can differ by hours.
            stop.update(until=max(stop["until"], now if stop["hold"] else min(now, at / 1e9 + DAY)), file=at)
    unknown = {name: stop for name, stop in stops.items() if not stop["hold"]}
    if any(stop != saved.get(name) for name, stop in unknown.items()) or unknown and unsearched(paths, archived):
        searched, found, first, complete = search(paths, unknown)
        for name, stop in unknown.items():
            # No stop is older than all the work. That file has lost its time.
            if name in found or stop["until"] < first:
                stop.update(hold=found.get(name), until=now)
    if attach and complete and (searched, stops) != (archived, saved):
        with suppress(PyramidError, OSError):
            write_hold(folder / OWNERS, {"schema": "pyramid-older-stops-v1", "archives": searched, "stops": stops})
    refusals_first = sorted(stops, key=lambda name: (not (saved_hold(folder / name) or {}).get("denied"), name))
    return [(folder / name, stops[name]["hold"], stops[name]["until"]) for name in refusals_first]


def saved_owners(folder):
    """The archives searched so far, and what is known about each stop. Lost or damaged answers are looked up again."""
    try:
        saved = load_json(folder / OWNERS)
        searched, stops = saved["archives"], saved["stops"]
        if (all(state is None or type(state) is str for state in searched.values())
                and all((stop["hold"] is None or HOLD.fullmatch(stop["hold"])) and type(stop["file"]) is int
                        and type(stop["until"]) in (int, float) for stop in stops.values())):
            return searched, stops
    except (PyramidError, OSError, KeyError, TypeError, AttributeError):
        pass
    return {}, {}


def unsearched(paths, searched):
    """Whether an archive is new, or was changed since it could not be read."""
    return any(name not in searched or searched[name] and searched[name] != archive_state(paths, name)
               for name in archives(paths))


def search(paths, names):
    """Read every ledger. Return the archives, each with its state if it could not be read, the hold that
    explains each name, the time of the first implementation and whether the current ledger was readable."""
    searched, found, first, complete = {}, {}, float("inf"), True
    for archive, entries in implementations(paths):
        if archive:
            searched[archive] = archive_state(paths, archive) if entries is None else None
        elif entries is None:
            complete = False
        for plan_id, nid, event_id, at, digests in entries or ():
            hold, at = hold_name(plan_id, nid, event_id), parse_time(at)
            first = min(first, at.timestamp()) if at else first
            # A damaged file can also be a hold itself.
            for name in names.keys() & {hold, *(digest + ".hold.json" for digest in digests)}:
                found[name] = hold
    return searched, found, first, complete


def keep_older_holds(paths):
    """Plan changes hide what explains a 5.3 stop. Keep the answer first."""
    with suppress(PyramidError, OSError):
        if older_files(paths["meta"] / "model-runs" / "checks"):
            with project_lock(paths):
                older_stops(paths, attach=True)


@dataclass(frozen=True)
class Check:
    """One implementation, the binding of its next Check and the files that can stop it.

    The guard covers the task itself or the blocking dependencies of a gate. For both, `own` records
    the node and the newest restore. For non-executable nodes it also records direct requirements
    and validating gates outside the guard. A task or gate does not add its own validators here.
    """
    binding: dict
    own: list
    hold: Path
    older: tuple
    unexplained: tuple
    ledger: Ledger

    @property
    def marker(self):
        return self.hold.with_suffix(".pending")

    @property
    def version(self):
        return canonical_sha256(self.own)

    def receipts(self, run):
        """The receipts which prove that a verified result concerns this version.

        `audit`, every scan and the preview ask only here. Checks of several versions can return an equal result.
        """
        for receipt in equal_runs(self.ledger.paths, run):
            version = receipt.get("audited_sha256")
            if self.ledger.proves(receipt) if version is None else version == self.version:
                yield receipt

    def refused_legacy(self, run):
        """After exhausting receipts that prove this version, keep any matching 5.3 finding visible."""
        return next((r for r in equal_runs(self.ledger.paths, run) if r.get("audited_sha256") is None), None)

    @property
    def candidate(self):
        """An explicit or approved result stays valid until its subject changes, whatever packet produced it."""
        return self.hold.with_name(canonical_sha256(["submission", self.binding, self.own]) + ".json")

    def automatic_outputs(self, packet):
        """An automatic Check uses the first packet's name, or the versioned name if that one is taken."""
        for parts in ([self.binding, packet], [self.binding, packet, self.own]):
            yield self.hold.with_name(canonical_sha256(parts) + ".json")

    def stop(self):
        paths = dict.fromkeys((self.marker, self.hold, *self.older, *self.unexplained))
        found = [record for record in map(saved_hold, paths) if record]
        notes = [f"Inspect the damaged record {record.pop('damaged')}." for record in found if "damaged" in record]
        notes += [f"No local history explains {path.name}." for path in self.unexplained]
        record = reduce(merge, found, None)
        return record and Stop(record, canonical_sha256([self.binding, self.own, record]), tuple(notes))

    def clear(self):
        """Drop a stop that nobody refused. While another file stops this Check, keep the spent record beside it."""
        for path in self.older:
            # A 5.3 session can have saved a refusal in the meantime.
            if not (saved_hold(path) or {}).get("denied"):
                with suppress(OSError):
                    path.unlink(missing_ok=True)
        if not any(path.exists() for path in (*self.older, *self.unexplained)):
            self.hold.unlink(missing_ok=True)


def audit_binding(plan, state, nid, baseline, assurance, frontier, *, project=None):
    guard = audit_mutation_guard(plan, state, nid, baseline, assurance, frontier)
    if project is not None and state.get("rules"):
        from pyramid_rule_gate import guard as bind_rules
        guard = bind_rules(project, plan, state, nid, guard)
    return run_binding(plan, "audit", node_map(plan)[nid], guard, state=state)


def audited(state, frontier, nid):
    return [state["nodes"][nid], frontier.get(nid)]


def audited_version(ledger, frontier, nid):
    """The audited node, and whatever else its result depends on that the binding leaves out."""
    plan, state = ledger.plan, ledger.state
    others = (audited(state, frontier, other) for other in beyond_guard(plan, node_map(plan)[nid]) if other != nid)
    return [*audited(state, frontier, nid), *others, *([ledger.restored] if ledger.restored else [])]


def locate(paths, binding, *, plan=None, state=None, frontier=None, older=None, ledger=None):
    """An implementation keeps its stops under its own event. Any other target keeps them for the plan."""
    ledger = ledger or Ledger(paths, plan or load_json(paths["plan"]), state or load_json(paths["state"]))
    own = audited_version(ledger, implementation_frontier(paths) if frontier is None else frontier, binding["node"])
    made = own[1]
    name, node = (hold_name(binding["plan_id"], binding["node"], event) for event in (made and made["event_id"], None))
    known, unexplained = [], []
    if made:
        at = parse_time(made["at"])
        for path, hold, until in older_stops(paths, attach=True) if older is None else older:
            if path.name != name and (hold == name or hold in (node, None) and (at is None or at.timestamp() <= until)):
                (known if hold else unexplained).append(path)
    return Check(binding, own, paths["meta"] / "model-runs" / "checks" / name, tuple(known), tuple(unexplained), ledger)


def pending_holds(paths, plan, state, pending):
    folder = paths["meta"] / "model-runs" / "checks"
    if not pending or not any(".hold." in path.name for path in listed(folder)):
        return []
    _, baseline, assurance = load_assurance_bundle(paths, plan)
    frontier, older, ledger = implementation_frontier(paths), older_stops(paths), Ledger(paths, plan, state)
    result = []
    for nid in sorted(pending):
        binding = audit_binding(plan, state, nid, baseline, assurance, frontier, project=paths["root"])
        stop = locate(paths, binding, frontier=frontier, older=older, ledger=ledger).stop()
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
        elif isinstance(exc, Exception):
            self.fail(exc)

    def fail(self, exc):
        """Report the saved stop, which can differ from this error when a write failed."""
        message = described(exc) + (". The previous approval has been consumed" if self.approval else "")
        try:
            with project_lock(self.paths):
                if isinstance(exc, (PyramidError, OSError)):  # Any other error leaves the outcome open.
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

    def remaining(self, *problems):
        """What a completed request leaves for the next one."""
        return beside(self.current(), *problems, self.problem)
