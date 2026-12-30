"""Global intent discovery. Only explicit local publication writes the inventory."""
from __future__ import annotations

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
    actions = group.add_subparsers(dest="action", required=True)
    discover = actions.add_parser("discover", help="Inspect only the selected roots")
    discover.add_argument("--root", action="append", required=True)
    discover.add_argument("--linked", action="store_true", help="Also scan registered Git worktrees")
    discover.add_argument("--scan-limit", type=int, default=10000)
    discover.add_argument("--apply", action="store_true", help="Refresh verified local inventory entries")
    output(discover)


def report(args, rows, coverage, *, published=0):
    rows.sort(key=lambda r: (r["plan_id"], r["selector"]))
    page = rows[args.offset:args.offset + args.limit]
    return dict(schema="pyramid-intents-v1", authority="reference_only", action=args.action,
                observed_at=utc_now(), rows=page, total=len(rows), returned=len(page),
                offset=args.offset, omitted=len(rows) - len(page),
                next_offset=args.offset + len(page) if args.offset + len(page) < len(rows) else None,
                coverage=coverage.report(), published=published)


def run(args):
    if not (1 <= args.limit <= 100 and args.offset >= 0):
        raise PyramidError("Use --limit 1-100 and a nonnegative --offset")
    if not 1 <= args.scan_limit <= 100000 or len(args.root) > 32:
        raise PyramidError("Use --scan-limit 1-100000 and at most 32 roots")
    coverage = sources.Coverage("selected")
    saved = sources.known(coverage)
    found = sources.discover(args, coverage, saved)
    view.classify_copies(found, saved)
    rows, published = [], 0
    for item in found.values():
        if args.apply and item["role"] == "project" and item["location"] == "verified":
            seen = item["value"]["observation"]
            try:
                store.refresh(seen["path"], discovered_guard=seen["guard"])
                published += 1
            except sources.ERRORS:
                coverage.gaps["publication-failed"] += 1
        rows.extend(view.rows(item))
    return report(args, rows, coverage, published=published), 0


def render(data):
    complete = "complete" if data["coverage"]["complete"] else "partial"
    lines = [f'{data["returned"]} of {data["total"]} intents ({data["omitted"]} omitted). '
             f'{data["coverage"]["scope"]} coverage: {complete}. Published {data["published"]}.']
    for row in data["rows"]:
        reasons = ", ".join(row["reasons"]) or row["role"]
        lines.extend([f'{row["plan_id"]}  {row["selector"]}  {row["title"] or ""}',
                      f'  {row["path"]}  {row["location"]}  {row["freshness"]} {row["validated_at"]}',
                      f'  {row["lifecycle"]}  {row["unfinished_count"]} unfinished  '
                      f'{row["paused_count"]} paused  {reasons}  → {row["next_action"]}'])
    for key in ("excluded", "gaps"):
        if data["coverage"][key]:
            lines.append(f'{key}: ' + ", ".join(f"{k}={v}" for k, v in data["coverage"][key].items()))
    if data["next_offset"] is not None:
        lines.append(f'Next page: --offset {data["next_offset"]}')
    return "\n".join(lines)
