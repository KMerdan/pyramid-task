"""Publish local, advisory measurements independently of the acceptance graph."""
from __future__ import annotations

from datetime import datetime, timezone
import json
import re

from pyramid_cli_options import add_json, add_project, add_version, expected_guard
from pyramid_coverage_planning import _local_git
from pyramid_coverage_reports import _unique
from pyramid_errors import PyramidError
from pyramid_files import present, project_paths
from pyramid_local import check_local, durable
from pyramid_measurement_reports import COMMIT, read_report, reports, require, safe_relative
from pyramid_state import check_expected_version, context_identity
from pyramid_storage import load_project
from pyramid_storage_plan import pin

LOCAL = ".pyramid/local-v1"
FILE = LOCAL + "/measurements.json"
MAX_BYTES = 256 << 10
SCHEMA = "pyramid-measurements-v1"
RUN_ID = r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}"


def add_commands(sub):
    parser = sub.add_parser("measure", help="Import existing reports for local monitoring without changing acceptance")
    add_project(parser)
    add_version(parser)
    add_json(parser)
    parser.add_argument("--run-id", required=True, help="Stable ID for one logical run across retries")
    parser.add_argument("--attempt", type=int, default=1, help="Increment for a retry that replaces this run")
    parser.add_argument("--task", help="Primary task associated with this run")
    parser.add_argument("--completed-at", help="Completion time in UTC, YYYY-MM-DDTHH:MM:SSZ")
    parser.add_argument("--commit", help="Reject results when HEAD differs from this full commit")
    tests = parser.add_mutually_exclusive_group()
    tests.add_argument("--junit", metavar="FILE", help="Existing JUnit XML report")
    tests.add_argument("--vitest", metavar="FILE", help="Existing Vitest JSON report")
    parser.add_argument("--lcov", metavar="FILE", help="Existing LCOV line report")
    parser.add_argument("--scope", choices=("project", "changed"), help="All reported lines (default) or changed lines")
    parser.add_argument("--base", help="Full local Git commit for changed-line coverage")


def current_commit(root):
    try:
        head = _local_git(root, "rev-parse", "--show-toplevel", "--verify", "HEAD^{commit}").splitlines()
    except PyramidError as error:
        raise PyramidError("Measurements require a Git worktree with a local HEAD commit") from error
    require(len(head) == 2 and root.samefile(head[0].decode()) and re.fullmatch(COMMIT, head[1].decode()),
            "Use a Git worktree root with a local HEAD commit")
    return head[1].decode()


def timestamp(value, now):
    require(re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z", value)
            and datetime.fromisoformat(value[:-1]) <= now, "Expected a UTC completion time no later than now")
    return value


def count(n):
    return type(n) is int and 0 <= n <= 10**9


def validate(row, tasks, now):
    """Reject unknown or malformed fields before carrying old records forward."""
    require(row.keys() <= {"run_id", "attempt", "task", "completed_at", "tests", "coverage"})
    require(re.fullmatch(RUN_ID, row["run_id"]) and count(row["attempt"]) and 1 <= row["attempt"] <= 10**6,
            "Invalid run ID or attempt")
    timestamp(row["completed_at"], now)
    if "task" in row:
        require(row["task"] in tasks and re.fullmatch(r"[A-Z][A-Z0-9-]{0,127}", row["task"]),
                "Expected an active primary plan node")
    require("coverage" in row or "tests" in row)
    if "tests" in row:
        tests = row["tests"]
        require(tests.keys() == {"format", "passed", "failed", "skipped"} and tests["format"] in ("junit", "vitest"))
        totals = [tests[k] for k in ("passed", "failed", "skipped")]
        require(all(map(count, totals)) and sum(totals) > 0)
    if "coverage" in row:
        c = row["coverage"]
        fields = {"format", "scope", "files", "covered", "total", "uncovered"}
        require(c["format"] == "lcov" and c["scope"] in ("project", "changed"))
        require(type(c["files"]) is int and 1 <= c["files"] <= 2048)
        if c["scope"] == "changed":
            fields.add("base")
            require(re.fullmatch(COMMIT, c["base"]))
        require(c.keys() == fields and count(c["covered"]) and count(c["total"]) and c["covered"] <= c["total"])
        examples = c["uncovered"]
        require(isinstance(examples, list) and len(examples) <= min(20, c["total"] - c["covered"]))
        require(len(set(examples)) == len(examples))
        for example in examples:
            name, _, line = example.rpartition(":")
            require(safe_relative(name) and len(example.encode()) <= 240 and re.fullmatch("[1-9][0-9]{0,8}", line))


def merge(index, new, tasks, now, explicit_time):
    validate(new, tasks, now)
    rows = index["runs"]
    require(isinstance(rows, list) and len(rows) <= 32)
    for item in rows:
        validate(item, tasks, now)
    require(len({r["run_id"] for r in rows}) == len(rows))
    require(all(a["completed_at"] >= b["completed_at"] for a, b in zip(rows, rows[1:])))
    previous = next((r for r in rows if r["run_id"] == new["run_id"]), None)
    if previous:
        require(previous.get("task") == new.get("task"), "Run ID belongs to a different task")
        if new["attempt"] < previous["attempt"]:
            return False
        if new["attempt"] == previous["attempt"]:
            if not explicit_time:
                new["completed_at"] = previous["completed_at"]
            require(all(k not in previous or previous[k] == v for k, v in new.items()),
                    "Conflicting report for the same attempt")
            if new.keys() <= previous.keys():
                return False
            new = {**previous, **new}
        require(new["completed_at"] >= previous["completed_at"], "Retry precedes the previous attempt")
        rows.remove(previous)
    rows.insert(0, new)
    rows.sort(key=lambda r: r["completed_at"], reverse=True)
    require(new in rows[:32], "Report is older than the retained measurements")
    del rows[32:]
    return True


def publish(args):
    paths = project_paths(args.project)
    root = paths["root"]
    file = root / FILE
    require(paths["project"].is_file(), "Expected a committed Pyramid project")
    check_local(paths, LOCAL)
    commit = current_commit(root)
    require(args.commit is None or args.commit == commit, "Stale Git commit")
    now = datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)
    row = dict(run_id=args.run_id, attempt=args.attempt,
               completed_at=args.completed_at if args.completed_at is not None else now.isoformat() + "Z")
    if args.task is not None:
        row["task"] = args.task
    # Keep reports bound to one committed generation. A measurement cannot
    # recover an interrupted write, schedule work, or emit a task event.
    with pin(root), pin(paths["lock"]):
        _, plan, state = load_project(root, recover=False)
        check_expected_version(plan, state, expected_guard(args))
        context = context_identity(plan, state)
    # Expensive report parsing and Git comparisons must not hold up writers.
    row.update(reports(args, root))
    with pin(root), pin(paths["lock"], exclusive=True):
        _, plan, state = load_project(root, recover=False)
        require(context_identity(plan, state) == context, "Plan changed during measurement")
        tasks = {n["id"] for n in plan["nodes"] if n["selection"] == "primary"}
        key = dict(schema=SCHEMA, plan_id=plan["plan_id"], revision=plan["revision"],
                   graph_version=state["graph_version"], context_id=context["id"], commit=commit)
        index = dict(key, runs=[])
        if present(file):
            old = json.loads(read_report(file, MAX_BYTES), object_pairs_hook=_unique)
            # Never reuse a draft index lacking the exact plan identity.
            if old.keys() == index.keys() - {"context_id"}:
                old["context_id"] = ""
            require(old.keys() == index.keys() and old["schema"] == SCHEMA, "Unsupported measurement file")
            require(all(type(old[k]) is type(v) for k, v in key.items()))
            if all(old[k] == v for k, v in key.items()):
                index = old
        changed = merge(index, row, tasks, now, args.completed_at is not None)
        require(current_commit(root) == commit, "Git HEAD changed during measurement")
        if changed:
            while len(json.dumps(index, separators=(",", ":")).encode()) >= MAX_BYTES:
                require(index["runs"][-1]["run_id"] != row["run_id"], "Too many report bytes")
                index["runs"].pop()
            durable(file, index)
        return index


def run(args):
    try:
        return publish(args), 0
    except (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError, OverflowError) as exc:
        raise PyramidError("Cannot import the supplied report or local measurements") from exc
