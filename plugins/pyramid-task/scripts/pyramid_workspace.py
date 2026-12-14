"""Bounded workspace queries and guarded mutations alongside pyramid.py."""
import argparse
import json
import sys
from pathlib import Path
from pyramid_files import load_json
from pyramid_errors import PyramidError
from pyramid_knowledge import view, record


def main():
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="operation", required=True)
    from pyramid_advisor import signals, record_advice, digests
    migration = sub.add_parser("layout")
    migration.add_argument("--project", type=Path, required=True)
    migration.add_argument("--action", choices=("preview", "apply", "rollback"), default="preview")
    migration.add_argument("--actor")
    migration.add_argument("--source")
    scan = sub.add_parser("signals")
    scan.add_argument("--project", type=Path, required=True)
    digest = sub.add_parser("digest")
    advise = sub.add_parser("advise")
    for cmd in (digest, advise):
        cmd.add_argument("--advice", type=Path, required=True)
        cmd.add_argument("--candidate", type=Path, required=cmd is digest)
    advise.add_argument("--review", type=Path)
    advise.add_argument("--actor", required=True)
    read = sub.add_parser("knowledge")
    read.add_argument("--role", choices=("advise", "plan", "execute", "check"), default="advise")
    read.add_argument("--focus")
    read.add_argument("--budget", type=int, default=8192)
    read.add_argument("--historical", action="store_true")
    write = sub.add_parser("record")
    write.add_argument("--proposal", type=Path, required=True)
    write.add_argument("--actor", required=True)
    for cmd in (read, write, advise):
        cmd.add_argument("--project", type=Path, required=True)
        cmd.add_argument("--expected-context", required=cmd is not read)
    args = parser.parse_args()
    if args.operation == "layout":
        from pyramid_layout import layout
        return layout(args.project, args.action, args.actor, args.source)
    if args.operation == "signals":
        return signals(args.project)
    if args.operation == "digest":
        return digests(load_json(args.advice), load_json(args.candidate))
    if args.operation == "advise":
        return record_advice(args.project, args.actor, args.expected_context, load_json(args.advice),
                             load_json(args.review) if args.review else None,
                             load_json(args.candidate) if args.candidate else None)
    if args.operation == "knowledge":
        return view(args.project, args.role, args.focus, args.budget, args.expected_context, args.historical)
    return record(args.project, args.actor, args.expected_context, load_json(args.proposal))


if __name__ == "__main__":
    try:
        print(json.dumps(main(), indent=2, ensure_ascii=False))
    except (PyramidError, OSError) as exc:
        sys.exit(str(exc))
