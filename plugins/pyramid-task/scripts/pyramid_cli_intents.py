"""Global intent discovery. Only explicit local publication writes the inventory."""
from __future__ import annotations

import pyramid_intent_decisions as decisions
import pyramid_intent_sources as sources
import pyramid_intents as view
import pyramid_inventory_io as store
from pyramid_errors import PyramidError
from pyramid_files import utc_now


def output(parser):
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--limit", default=20, type=int, help="Rows to return (1-100)")
    parser.add_argument("--offset", default=0, type=int)


def add_commands(sub):
    group = sub.add_parser("intents", help="Find work across projects without changing any project")
    output(group)
    group.add_argument("--check-limit", type=int, default=256,
                       help="Maximum known sources to validate in this read")
    modes = group.add_mutually_exclusive_group()
    for mode in ("attention", "all", "orphans"):
        modes.add_argument("--" + mode, dest="view", action="store_const", const=mode)
    actions = group.add_subparsers(dest="action")
    show = actions.add_parser("show", help="Read unfinished tasks by exact selector or unique plan ID")
    show.add_argument("selector")
    show.add_argument("--task")
    show.add_argument("--root", help="Verify an exact location without refreshing its inventory record")
    output(show)
    doctor = actions.add_parser("doctor", help="Diagnose missing sources and incomplete index coverage")
    doctor.add_argument("--check-limit", type=int, default=256)
    output(doctor)
    discover = actions.add_parser("discover", help="Inspect only the selected roots")
    discover.add_argument("--root", action="append", required=True)
    discover.add_argument("--linked", action="store_true", help="Also scan registered Git worktrees")
    discover.add_argument("--scan-limit", type=int, default=10000)
    discover.add_argument("--apply", action="store_true", help="Refresh verified local inventory entries")
    output(discover)
    for name in decisions.ACTIONS:
        action = actions.add_parser(name, help="Review or update only the local inventory")
        action.add_argument("selector")
        if name == "relink":
            action.add_argument("--to", required=True, help="Verified new project location")
        mode = action.add_mutually_exclusive_group()
        mode.add_argument("--preview", action="store_true", help="Review without writing (default)")
        mode.add_argument("--apply", action="store_true")
        action.add_argument("--expected", help="Decision digest from the preview")
        action.add_argument("--json", action="store_true")


def report(args, rows, coverage, *, published=0):
    rows.sort(key=lambda r: (r["plan_id"], r["selector"]))
    page = rows[args.offset:args.offset + args.limit]
    return dict(schema="pyramid-intents-v1", authority="reference_only", action=args.action,
                observed_at=utc_now(), rows=page, total=len(rows), returned=len(page),
                offset=args.offset, omitted=len(rows) - len(page),
                next_offset=args.offset + len(page) if args.offset + len(page) < len(rows) else None,
                coverage=coverage.report(), published=published)


def discover(args):
    if not 1 <= args.scan_limit <= 100000 or len(args.root) > 32:
        raise PyramidError("Use --scan-limit 1-100000 and at most 32 roots")
    coverage = sources.Coverage("selected")
    saved = sources.known(coverage)
    found = sources.discover(args, coverage, saved)
    view.classify_copies(found, saved)
    decisions.annotate(found, coverage)
    rows, published = [], 0
    for item in found.values():
        if args.apply and item["role"] != "copy-candidate" and item["location"] == "verified":
            seen = item["value"]["observation"]
            try:
                store.refresh(seen["path"], discovered_guard=seen["guard"])
                published += 1
            except sources.ERRORS:
                coverage.gaps["publication-failed"] += 1
        rows.extend(view.rows(item))
    return report(args, rows, coverage, published=published), 0


def listing(args):
    named = args.action == "show" and args.root
    coverage = sources.Coverage("selected" if named else "known")
    saved = sources.known(coverage)
    if named:
        try:
            coverage.paths = 1
            key, item = sources.candidate(sources.selected_path(named), saved)
            if not item:
                raise PyramidError("Unverified project")
        except sources.ERRORS as error:
            raise PyramidError("No verified source at the selected root. Check intents doctor") from error
        found = {key: item}
        requested = args.selector
    elif args.action == "show":
        # Only visit the requested project. Duplicate plan labels never select a root.
        candidates = [dict(row, key=k) for k, value in saved.items()
                      for row in view.rows(dict(value=value, role="project", location="uncertain", reasons=[]))]
        match = view.select(candidates, args.selector)
        if args.selector != match["selector"] and coverage.gaps:
            raise PyramidError("Index incomplete. Use an exact selector")
        key, requested = match["key"], match["selector"]
        found = sources.revisit({key: saved[key]}, coverage, limit=1)
    else:
        found = sources.revisit(saved, coverage, limit=args.check_limit)
    view.classify_copies(found, saved)
    decisions.annotate(found, coverage)
    view.diagnose(found, coverage)
    records = {row["selector"]: (row, item) for item in found.values() for row in view.rows(item)}
    rows = [row for row, _ in records.values()]
    if args.action == "show":
        row = view.select(rows, requested)
        item = found[key]
        if row["role"] == "history":
            if args.task:
                raise PyramidError("Use history to inspect a historical task")
        else:
            row.update(sources.task_rows(item, node=args.task, offset=args.offset, limit=args.limit))
        args.offset = 0  # show pages the tasks of one intent.
        return report(args, [row], coverage)
    if args.action == "attention":
        rows = [row for row in rows if view.attention(row)]
    elif args.action == "orphans":
        rows = [row for row in rows if row["possible_orphan"] and not row["dismissed"]]
    result = report(args, rows, coverage)
    for row in result["rows"]:
        if row["role"] != "history":
            row.update(sources.task_rows(records[row["selector"]][1]))
    return result


def run(args):
    if not (1 <= args.limit <= 100 and args.offset >= 0 and 1 <= args.check_limit <= sources.MAX_RECORDS):
        raise PyramidError("Use --limit 1-100, --check-limit 1-20000 and a nonnegative --offset")
    if args.action and args.view:
        raise PyramidError("Choose one intent view or action")
    if args.action in decisions.ACTIONS:
        return decisions.decide(args), 0
    if args.action == "discover":
        return discover(args)
    args.action = args.action or args.view or "attention"
    return listing(args), 0


def render(data):
    if data["schema"] == decisions.SCHEMA:
        mode = "Applied" if data["applied"] else "Preview"
        lines = [f'{mode} {data["action"]}  {data["selector"]} (local inventory only)',
                 f'  {data["previous_path"]}  {data["previous_status"]}  {data["previous_guard"]}']
        if data["proposed_path"]:
            lines.append(f'→ {data["proposed_path"]}  {data["proposed_status"]}  {data["proposed_guard"] or "—"}')
        if data["reasons"]:
            lines.append("Blocked: " + ", ".join(data["reasons"]))
        elif not data["applied"]:
            lines.append(f'Confirm with --apply --expected {data["expected"]}')
        return "\n".join(lines)
    complete = "complete" if data["coverage"]["complete"] else "partial"
    lines = [f'{data["returned"]} of {data["total"]} intents ({data["omitted"]} omitted). '
             f'{data["coverage"]["scope"]} coverage: {complete}. Published {data["published"]}.']
    for row in data["rows"]:
        reasons = ", ".join(row["reasons"]) or row["role"]
        lines.extend([f'{row["plan_id"]}  {row["selector"]}  {row["title"] or ""}',
                      f'  {row["path"]}  {row["location"]}  {row["freshness"]} {row["validated_at"]}',
                      f'  {row["lifecycle"]}  {row["unfinished_count"]} unfinished  '
                      f'{row["paused_count"]} paused  {reasons}  → {row["next_action"]}'])
        if "newer-than-index" in row["reasons"]:
            lines.append("  Use intents show SELECTOR --root DIR or reconcile with intents discover --root DIR --apply.")
        for task in row.get("tasks", []):
            info = task["recovery"]
            lines.append(f'    {task["id"]}  {task["execution"]}  {task["verification"]}  '
                         f'owner {task["owner"] or "—"}  paused by {task["paused_by"] or "—"}  '
                         f'handoff {info["handoff"]["status"]}  checkpoint {info["checkpoint"]["status"]}')
        if row.get("omitted_tasks"):
            lines.append(f'    {row["omitted_tasks"]} unfinished tasks omitted')
    for key in ("excluded", "gaps"):
        if data["coverage"][key]:
            lines.append(f'{key}: ' + ", ".join(f"{k}={v}" for k, v in data["coverage"][key].items()))
    if data["next_offset"] is not None:
        lines.append(f'Next page: --offset {data["next_offset"]}')
    return "\n".join(lines)
